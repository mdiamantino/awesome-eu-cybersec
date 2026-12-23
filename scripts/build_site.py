#!/usr/bin/env python3
"""Generate the static, crawlable website from data/resources/*.yml.

Run:  python scripts/build_site.py                  # write _site/
      python scripts/build_site.py --out /tmp/site  # write somewhere else

Page copy lives in data/site.yml. Output is plain HTML with no JavaScript. The
build fails on duplicate titles, out-of-range metadata, broken internal links or
an entry that no page lists.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from collections import Counter
from dataclasses import dataclass, field
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml

from build import REGULATIONS, _matches, pages_url
from common import DATA, ROOT, anchor, load_all, subcategory_order
from flags import flag

SITE_FILE = DATA / "site.yml"
ASSETS = ROOT / "assets"
NAME = "Awesome EU Cybersecurity"
LICENSE_URL = "https://creativecommons.org/publicdomain/zero/1.0/"
TITLE_MAX = 60
DESCRIPTION_RANGE = (110, 160)

CSS = """
:root{color-scheme:light dark;--bg:#fff;--fg:#1a2230;--mute:#566074;--line:#dde2ea;--link:#0b4fd6}
@media(prefers-color-scheme:dark){:root{--bg:#0f131b;--fg:#e6eaf2;--mute:#9aa5b8;--line:#2a3240;--link:#8ab4ff}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:1rem/1.6 system-ui,sans-serif}
header,main,footer{max-width:52rem;margin:auto;padding:1rem 1.25rem}
header{display:flex;flex-wrap:wrap;gap:.25rem 1.5rem;justify-content:space-between;border-bottom:1px solid var(--line)}
footer{margin-top:3rem;border-top:1px solid var(--line);color:var(--mute);font-size:.9rem}
a{color:var(--link);text-underline-offset:.15em}
h1{font-size:clamp(1.7rem,5vw,2.4rem);line-height:1.2;margin:1.5rem 0 .75rem;text-wrap:balance}
h2{font-size:1.35rem;margin:2.5rem 0 .5rem;scroll-margin-top:1rem}
h3{font-size:1.05rem;margin:0;overflow-wrap:anywhere}
ul{padding-left:1.2rem}li{margin:.3rem 0}
.entries{list-style:none;padding:0}.entries li{padding:.9rem 0;margin:0;border-top:1px solid var(--line)}
.entries p{margin:.25rem 0}.meta,.crumbs{color:var(--mute);font-size:.875rem}
.links{columns:18rem;column-gap:2rem}.links li{break-inside:avoid}
""".strip()


@dataclass
class Page:
    path: str  # "" for the home page, otherwise "slug/"
    nav: str
    title: str
    description: str
    h1: str
    intro: str
    # (heading, entries) in display order
    groups: list[tuple[str, list[dict]]] = field(default_factory=list)
    related: list[str] = field(default_factory=list)

    @property
    def entries(self) -> list[dict]:
        return [e for _, items in self.groups for e in items]


def by_name(entries) -> list[dict]:
    return sorted(entries, key=lambda e: e["name"].lower())


def country(entry: dict) -> str:
    return entry["country_or_body"].split("/", 1)[0].strip()


def topic_page(spec: dict, categories, entries_by_slug) -> Page:
    category = next(c for c in categories if c.slug == spec["category"])
    pool = entries_by_slug[category.slug]
    wanted = spec.get("subcategories") or subcategory_order(category, pool)
    groups = [(s, by_name(e for e in pool if e["subcategory"] == s)) for s in wanted]

    if spec.get("regulation"):
        _, _, tags, phrases = next(r for r in REGULATIONS if r[0] == spec["regulation"])
        seen = {e["url"] for _, items in groups for e in items}
        for other in categories:
            extra = by_name(
                e for e in entries_by_slug[other.slug]
                if e["url"] not in seen and _matches(e, tags, phrases)
            )
            seen |= {e["url"] for e in extra}
            groups.append((f"Related: {other.name}", extra))

    groups = [(h, items) for h, items in groups if items]
    n = sum(len(items) for _, items in groups)
    return Page(
        path=f"{spec['slug']}/", nav=spec["nav"], title=spec["title"],
        description=spec["description"].format(n=n), h1=spec["title"],
        intro=spec["intro"], groups=groups,
    )


def country_page(name: str, agency: str, categories, entries_by_slug) -> Page:
    groups = [
        (c.name, by_name(e for e in entries_by_slug[c.slug] if country(e) == name))
        for c in categories
    ]
    groups = [(h, items) for h, items in groups if items]
    entries = [e for _, items in groups for e in items]
    in_name = f"the {name}" if name == "Netherlands" else name
    kinds = Counter(e["entry_type"] for e in entries)
    mix = ", ".join(f"{k.lower()} ({n})" for k, n in kinds.most_common(4))
    makers = Counter(
        e["country_or_body"].split("/", 1)[1] for e in entries if "/" in e["country_or_body"]
    )
    top = [m for m, _ in makers.most_common(4)]
    listed = ", ".join(top[:-1]) + f" and {top[-1]}" if len(top) > 1 else "".join(top)
    return Page(
        path=f"countries/{anchor(name)}/", nav=name,
        title=f"Cybersecurity in {in_name}: {agency} Guides and Tools",
        description=(
            f"{len(entries)} verified cybersecurity resources from {in_name}: standards, "
            f"official guidance and open-source tools from {agency} and other organisations."
        ),
        h1=f"Cybersecurity resources from {in_name}",
        intro=(
            f"This page lists {len(entries)} resources maintained in {in_name}, grouped by "
            f"topic. Maintainers include {listed}. By type, the "
            f"most common are: {mix}. EU-wide rules and guidance apply here too and are "
            "covered on the topic pages."
        ),
        groups=groups,
    )


def build_pages(config: dict, categories, entries_by_slug) -> list[Page]:
    topics = [topic_page(s, categories, entries_by_slug) for s in config["pages"]]
    counts = Counter(country(e) for v in entries_by_slug.values() for e in v)
    countries = [
        country_page(name, config["country_agencies"][name], categories, entries_by_slug)
        for name, n in counts.most_common()
        if n >= config["country_minimum"] and name not in ("EU", "Europe", "International")
    ]
    pages = topics + countries

    # Link each page to those it shares the most entries with.
    for page in pages:
        urls = {e["url"] for e in page.entries}
        shared = {p.path: len(urls & {e["url"] for e in p.entries}) for p in pages if p is not page}
        page.related = [p for p, n in sorted(shared.items(), key=lambda kv: -kv[1]) if n][:6]
    return pages


def render_entry(entry: dict) -> str:
    maker = f"{flag(entry['country_or_body'])} {entry['country_or_body']}"
    meta = [maker, entry["entry_type"], (entry.get("hosting_note") or "").replace("[", "").replace("] ", ", ").replace("]", ""),
            entry.get("license"), f"verified {entry['last_verified']}"]
    if entry.get("confidence") == "medium":
        meta.append("medium confidence")
    out = [
        f'<li><h3><a href="{escape(entry["url"])}">{escape(entry["name"])}</a></h3>',
        f"<p>{escape(entry['description'])}</p>",
        f'<p class="meta">{escape(" · ".join(m for m in meta if m))}',
    ]
    if entry.get("repo"):
        out.append(f' · <a href="{escape(entry["repo"])}">source code of {escape(entry["name"])}</a>')
    out.append("</p>")
    if entry.get("notes"):
        out.append(f'<p class="meta">Note: {escape(entry["notes"])}</p>')
    return "".join(out) + "</li>"


def link_list(pages: list[Page], root: str) -> str:
    items = "".join(
        f'<li><a href="{root}{p.path}">{escape(p.nav)}</a> ({len(p.entries)})</li>' for p in pages
    )
    return f'<ul class="links">{items}</ul>'


def json_ld(page: Page, base: str, modified: str, repo: str, total: int) -> str:
    url = base + page.path
    site_id = {"@type": "WebSite", "@id": f"{base}#website", "name": NAME, "url": base}
    if not page.path:
        graph = [
            {**site_id, "description": page.description, "inLanguage": "en",
             "sameAs": f"https://github.com/{repo}"},
            {"@type": "Dataset", "name": f"{NAME} dataset", "url": url,
             "description": (
                 f"Structured list of {total} verified European cybersecurity resources with "
                 "description, maintainer, country, type, licence and date of last verification."),
             "license": LICENSE_URL, "isAccessibleForFree": True, "dateModified": modified,
             "creator": {"@type": "Person", "name": "Mark Diamantino Caribé",
                         "url": f"https://github.com/{repo.split('/')[0]}"},
             "distribution": [
                 {"@type": "DataDownload", "encodingFormat": "application/json",
                  "contentUrl": f"{base}ecosystem.json"},
                 {"@type": "DataDownload", "encodingFormat": "application/yaml",
                  "contentUrl": f"{base}ecosystem.yml"}]},
        ]
    else:
        graph = [
            {"@type": "CollectionPage", "url": url, "name": page.title,
             "description": page.description, "inLanguage": "en", "dateModified": modified,
             "license": LICENSE_URL, "isPartOf": site_id,
             "mainEntity": {
                 "@type": "ItemList", "numberOfItems": len(page.entries),
                 "itemListElement": [
                     {"@type": "ListItem", "position": i, "name": e["name"], "url": e["url"]}
                     for i, e in enumerate(page.entries, 1)]}},
            {"@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": NAME, "item": base},
                {"@type": "ListItem", "position": 2, "name": page.nav, "item": url}]},
        ]
    data = json.dumps({"@context": "https://schema.org", "@graph": graph}, ensure_ascii=False)
    # "<" cannot be allowed to close the script element early.
    return data.replace("<", "\\u003c")


def render(page: Page, body: str, *, base: str, repo: str, modified: str, total: int) -> str:
    root = "../" * page.path.count("/")
    url = base + page.path
    title, description = escape(page.title), escape(page.description)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<meta name="description" content="{description}">
<link rel="canonical" href="{url}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{NAME}">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{description}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{base}og.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{NAME}">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="{root}favicon.svg" type="image/svg+xml">
<style>{CSS}</style>
<script type="application/ld+json">{json_ld(page, base, modified, repo, total)}</script>
</head>
<body>
<header><a href="{root or './'}">{NAME}</a><a href="https://github.com/{repo}">GitHub repository</a></header>
<main>
{body}
</main>
<footer><p>Published under <a href="{LICENSE_URL}" rel="license">CC0 1.0</a>. Last update: <time datetime="{modified}">{modified}</time>.
Found a mistake or a gap? <a href="https://github.com/{repo}/blob/main/CONTRIBUTING.md">Contribute on GitHub</a>.
This index is a starting point, not legal advice.</p></footer>
</body>
</html>
"""


def page_body(page: Page, pages: list[Page]) -> str:
    root = "../" * page.path.count("/")
    lookup = {p.path: p for p in pages}
    parts = [
        f'<nav class="crumbs" aria-label="Breadcrumb"><a href="{root}">Home</a> / {escape(page.nav)}</nav>',
        f"<h1>{escape(page.h1)}</h1>", f"<p>{escape(page.intro)}</p>",
    ]
    if len(page.groups) > 1:
        toc = "".join(
            f'<li><a href="#{escape(anchor(h))}">{escape(h)}</a> ({len(items)})</li>'
            for h, items in page.groups
        )
        parts.append(f'<nav aria-label="On this page"><ul class="links">{toc}</ul></nav>')
    for heading, items in page.groups:
        parts.append(f'<h2 id="{escape(anchor(heading))}">{escape(heading)}</h2>')
        parts.append('<ul class="entries">' + "".join(map(render_entry, items)) + "</ul>")
    if page.related:
        parts.append("<h2>See also</h2>" + link_list([lookup[r] for r in page.related], root))
    return "\n".join(parts)


def home_body(pages: list[Page], total: int, repo: str) -> str:
    topics = [p for p in pages if not p.path.startswith("countries/")]
    countries = [p for p in pages if p.path.startswith("countries/")]
    gh = f"https://github.com/{repo}"
    return f"""<h1>EU cybersecurity regulations, standards and open-source tools</h1>
<p>{NAME} is a free index of {total} resources for working with European cybersecurity rules:
NIS2, DORA, the Cyber Resilience Act, GDPR, the AI Act and eIDAS. It covers official guidance,
technical standards, certification schemes and the open-source tools that European agencies,
universities and projects publish.</p>
<p>Every link has been opened and its content checked against the description. The
<a href="{gh}/blob/main/docs/METHODOLOGY.md">verification methodology</a> is public.</p>
<h2>Browse by regulation and topic</h2>
{link_list(topics, "")}
<h2>Browse by country</h2>
{link_list(countries, "")}
<p>More countries are covered on the <a href="national-authorities/">national authorities</a> page.</p>
<h2>Use the data</h2>
<p>The whole list can be downloaded as <a href="ecosystem.json">JSON</a> or <a href="ecosystem.yml">YAML</a>
under CC0, with no attribution required. The source is in the <a href="{gh}">GitHub repository</a>,
where corrections and additions are welcome.</p>"""


def check(pages: list[Page], html: dict[str, str], all_urls: set[str]) -> list[str]:
    errors = []
    for attr in ("title", "description", "path"):
        for value, n in Counter(getattr(p, attr) for p in pages).items():
            if n > 1:
                errors.append(f"duplicate {attr}: {value}")
    low, high = DESCRIPTION_RANGE
    for p in pages:
        if len(p.title) > TITLE_MAX:
            errors.append(f"{p.path or 'home'}: title is {len(p.title)} characters, limit {TITLE_MAX}")
        if not low <= len(p.description) <= high:
            errors.append(f"{p.path or 'home'}: description is {len(p.description)} characters, want {low} to {high}")
    missing = all_urls - {e["url"] for p in pages for e in p.entries}
    errors += [f"not listed on any page: {u}" for u in sorted(missing)]

    files = {"og.png", "favicon.svg", "ecosystem.json", "ecosystem.yml"}
    for path, text in html.items():
        ids = re.findall(r'\bid="([^"]+)"', text)
        errors += [f"{path}: duplicate id {i}" for i, n in Counter(ids).items() if n > 1]
        for href in re.findall(r'href="([^"]+)"', text):
            if href.startswith("https://"):
                continue
            if href.startswith("#"):
                if href[1:] not in ids:
                    errors.append(f"{path}: dead anchor {href}")
                continue
            target = os.path.normpath(os.path.join("/", path, href)).lstrip("/")
            if target and target not in files and f"{target}/" not in html:
                errors.append(f"{path}: dead link {href}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "_site")
    parser.add_argument("--repo", default="mdiamantino/awesome-eu-cybersec", help="owner/name")
    parser.add_argument("--base-url", help="public URL; defaults to the GitHub Pages address of --repo")
    args = parser.parse_args()
    base = (args.base_url or pages_url(args.repo)).rstrip("/") + "/"

    config = yaml.safe_load(SITE_FILE.read_text(encoding="utf-8"))
    categories, entries_by_slug = load_all()
    everything = [e for v in entries_by_slug.values() for e in v]
    total = len(everything)
    pages = build_pages(config, categories, entries_by_slug)
    home = Page(path="", nav=NAME, title=config["home"]["title"], h1="", intro="",
                description=config["home"]["description"].format(n=total))

    # Dates come from the data, so an unrelated rebuild never claims fresh content.
    latest = max(e["last_verified"] for e in everything)
    dates = {p.path: max(e["last_verified"] for e in p.entries) for p in pages} | {"": latest}
    common = dict(base=base, repo=args.repo, total=total)
    html = {"": render(home, home_body(pages, total, args.repo), modified=latest, **common)}
    for page in pages:
        html[page.path] = render(page, page_body(page, pages), modified=dates[page.path], **common)

    errors = check([home, *pages], html, {e["url"] for e in everything})
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1

    for path, text in html.items():
        target = args.out / path / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    (args.out / "404.html").write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="robots" content="noindex">'
        f'<title>Page not found</title><h1>Page not found</h1><p><a href="{base}">Go to {NAME}</a></p></html>\n',
        encoding="utf-8")
    urls = "".join(f"<url><loc>{base}{p}</loc><lastmod>{dates[p]}</lastmod></url>\n" for p in html)
    (args.out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}</urlset>\n', encoding="utf-8")
    # google*.html proves site ownership to Search Console and must stay published.
    for source in (ASSETS / "og.png", ASSETS / "favicon.svg", *ASSETS.glob("google*.html"),
                   DATA / "ecosystem.json", DATA / "ecosystem.yml"):
        shutil.copy(source, args.out / source.name)
    print(f"wrote {len(html)} pages for {base}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
