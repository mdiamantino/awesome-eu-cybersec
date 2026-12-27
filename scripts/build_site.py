#!/usr/bin/env python3
"""Generate the static, crawlable website from data/resources/*.yml.

Run:  python scripts/build_site.py                  # write _site/
      python scripts/build_site.py --out /tmp/site  # write somewhere else

Page copy lives in data/site.yml, styles, script and fonts in assets/site/. Every
page is complete without JavaScript; the script only adds search and filtering. The
build fails on duplicate titles, out-of-range metadata, broken internal links or
an entry that no page lists.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml

from build import REGULATIONS, _matches, pages_url
from common import DATA, ROOT, anchor, load_all, subcategory_order
from guilloche import rosette

SITE_FILE = DATA / "site.yml"
ASSETS = ROOT / "assets"
STATIC = ASSETS / "site"
NAME = "Awesome EU Cybersecurity"
LICENSE_URL = "https://creativecommons.org/publicdomain/zero/1.0/"
TITLE_MAX = 60
DESCRIPTION_RANGE = (110, 160)
FONT = "commissioner-latin-flar-normal.woff2"
# Changes whenever a style or the script does, so no visitor gets a stale copy.
VERSION = hashlib.sha256(b"".join((STATIC / f).read_bytes() for f in ("site.css", "site.js"))).hexdigest()[:8]
MARK = (
    '<svg viewBox="-12 -12 24 24" aria-hidden="true">'
    + "".join(f'<ellipse cx="5" rx="6" ry="3.4" transform="rotate({a})"/>' for a in range(0, 360, 45))
    + "</svg>"
)

# Country hues walk the same range of inks as the topic pages.
COUNTRY_HUES = (245, 272, 20, 215, 190, 342, 205, 355, 300, 330)

# Europe as a tile grid: (code, name, column, row). Tiles sit roughly where the
# country does. EU members without an entry still get a tile, so gaps are visible.
TILES = (
    ("IS", "Iceland", 1, 1), ("NO", "Norway", 5, 1), ("SE", "Sweden", 6, 1), ("FI", "Finland", 7, 1),
    ("IE", "Ireland", 1, 2), ("UK", "United Kingdom", 2, 2), ("DK", "Denmark", 5, 2),
    ("EE", "Estonia", 7, 2),
    ("NL", "Netherlands", 4, 3), ("DE", "Germany", 5, 3), ("PL", "Poland", 6, 3),
    ("LV", "Latvia", 7, 3),
    ("BE", "Belgium", 3, 4), ("LU", "Luxembourg", 4, 4), ("CZ", "Czechia", 5, 4),
    ("SK", "Slovakia", 6, 4), ("LT", "Lithuania", 7, 4),
    ("FR", "France", 3, 5), ("CH", "Switzerland", 4, 5), ("AT", "Austria", 5, 5),
    ("HU", "Hungary", 6, 5), ("RO", "Romania", 7, 5),
    ("PT", "Portugal", 1, 6), ("ES", "Spain", 2, 6), ("IT", "Italy", 4, 6),
    ("SI", "Slovenia", 5, 6), ("HR", "Croatia", 6, 6), ("BG", "Bulgaria", 7, 6),
    ("MT", "Malta", 4, 7), ("EL", "Greece", 6, 7), ("CY", "Cyprus", 7, 7),
)
SUPRANATIONAL = ("EU", "Europe", "International")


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
    hue: int = 200
    act: str = ""
    blurb: str = ""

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
        hue=spec["hue"], act=spec.get("act", ""), blurb=spec["blurb"],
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
        if n >= config["country_minimum"] and name not in SUPRANATIONAL
    ]
    for page, hue in zip(countries, COUNTRY_HUES):
        page.hue = hue
    pages = topics + countries

    # Link each page to those it shares the most entries with.
    for page in pages:
        urls = {e["url"] for e in page.entries}
        shared = {p.path: len(urls & {e["url"] for e in p.entries}) for p in pages if p is not page}
        page.related = [p for p, n in sorted(shared.items(), key=lambda kv: -kv[1]) if n][:6]
    return pages


def long_date(iso) -> str:
    d = date.fromisoformat(str(iso))
    return f"{d.day} {d:%B %Y}"


def maker(entry: dict) -> str:
    """'Spain/CCN' reads as 'CCN, Spain'."""
    place, _, body = entry["country_or_body"].partition("/")
    return f"{body.strip()}, {place.strip()}" if body else place.strip()


def render_entry(entry: dict, line: int) -> str:
    name, kind = escape(entry["name"]), entry["entry_type"]
    note = re.sub(r"[\[\]]", "", entry.get("hosting_note") or "").strip()
    note = note.replace("Open Source", "Open source").replace("EU-Hosted", "Hosted in the EU")
    facts = [f"<li>{escape(maker(entry))}</li>", f"<li>{escape(kind.capitalize())}</li>"]
    licence = ", ".join(x for x in (note, entry.get("license")) if x)
    if licence:
        facts.append(f"<li>{escape(licence)}</li>")
    if entry.get("repo"):
        facts.append(f'<li><a href="{escape(entry["repo"])}">Source code<span class="sr"> of {name}</span></a></li>')
    facts.append(f'<li class="date">Checked {long_date(entry["last_verified"])}</li>')
    notes = ""
    if entry.get("confidence") == "medium":
        notes += '<p class="caution">Medium confidence: double-check this one before relying on it.</p>'
    if entry.get("notes"):
        notes += f'<p class="note">{escape(entry["notes"])}</p>'
    return (
        f'<li class="entry" data-line="{line}" data-kind="{escape(kind)}"><div>'
        f'<h3><a href="{escape(entry["url"])}">{name}</a></h3>'
        f"<p>{escape(entry['description'])}</p>{notes}</div>"
        f'<ul class="facts">{"".join(facts)}</ul></li>'
    )


def topic_rows(pages: list[Page], root: str) -> str:
    items = "".join(
        f'<li style="--hue:{p.hue}"><a href="{root}{p.path}">'
        f"{rosette(p.path, len(p.entries))}"
        f'<span class="name">{escape(p.nav)}</span> <span class="count">{len(p.entries)}</span>'
        + (f' <span class="blurb">{escape(p.blurb)}</span>' if p.blurb else "")
        + "</a></li>"
        for p in pages
    )
    return f'<ul class="rows">{items}</ul>'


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
<link rel="preload" href="{root}{FONT}" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="{root}site.css?v={VERSION}">
<script src="{root}site.js?v={VERSION}" defer></script>
<script type="application/ld+json">{json_ld(page, base, modified, repo, total)}</script>
</head>
<body style="--hue:{page.hue}">
<a class="skip" href="#main">Skip to content</a>
<header class="top"><a class="brand" href="{root or './'}">{MARK}{NAME}</a>
<nav aria-label="Main"><a href="{root}#regulations">Regulations</a><a href="{root}#topics">Topics</a><a href="{root}#countries">Countries</a><a href="https://github.com/{repo}">GitHub</a></nav></header>
<main id="main">
{body}
</main>
<footer><div><p>Found a mistake or a gap? <a href="https://github.com/{repo}/blob/main/CONTRIBUTING.md">Contribute on GitHub</a>.</p>
<p>Published under <a href="{LICENSE_URL}" rel="license">CC0 1.0</a>. Last update: <time datetime="{modified}">{long_date(modified)}</time>.</p>
<p>An independent community index, not an EU service. It is a starting point, not legal advice.</p></div></footer>
</body>
</html>
"""


def page_body(page: Page, pages: list[Page]) -> str:
    root = "../" * page.path.count("/")
    lookup = {p.path: p for p in pages}
    n = len(page.entries)
    act = f'<p class="act">{escape(page.act)}</p>' if page.act else ""
    parts = [
        f'<div class="masthead"><div class="wrap"><div class="lead">'
        f'<nav class="crumbs" aria-label="Breadcrumb"><a href="{root}">Home</a> / {escape(page.nav)}</nav>'
        f"<h1>{escape(page.h1)}</h1>{act}<p>{escape(page.intro)}</p></div>"
        f'<div class="seal">{rosette(page.path, n)}</div></div></div>'
        '<div class="wrap listing"><aside>'
    ]
    kinds = Counter(e["entry_type"] for e in page.entries)
    options = "".join(
        f'<option value="{escape(k)}">{escape(k.capitalize())} ({c})</option>' for k, c in kinds.most_common()
    )
    parts.append(
        '<form class="filter" role="search" hidden><label for="filter">Filter this page</label>'
        '<input id="filter" type="search" autocomplete="off" spellcheck="false">'
        f'<label for="kind">Type</label><select id="kind"><option value="">All types</option>{options}</select>'
        f'<p class="status" role="status">{n} resources</p></form>'
    )
    if len(page.groups) > 1:
        toc = "".join(
            f'<li><a href="#{escape(anchor(h))}">{escape(h)}</a> <span class="count">{len(items)}</span></li>'
            for h, items in page.groups
        )
        parts.append(
            f'<nav class="toc" aria-label="On this page"><details open><summary>On this page</summary><ul>{toc}</ul></details></nav>')
    parts.append('</aside><div class="groups">')
    line = 0
    for heading, items in page.groups:
        rows = "".join(render_entry(e, i) for i, e in enumerate(items, line))
        line += len(items)
        slug = escape(anchor(heading))
        parts.append(
            f'<section class="group" aria-labelledby="{slug}"><h2 id="{slug}">{escape(heading)}</h2>'
            f'<ul class="entries">{rows}</ul></section>')
    parts.append('<p class="none" hidden>Nothing on this page matches. <button type="button">Clear the filter</button></p></div></div>')
    if page.related:
        parts.append('<section class="wrap related"><h2>See also</h2>'
                     + topic_rows([lookup[r] for r in page.related], root) + "</section>")
    return "\n".join(parts)


def home_index(pages: list[Page], everything: list[dict]) -> list[tuple[Page, dict]]:
    """Pair each entry with the first topic page that lists it, own sections first.

    The order is the order of the lines in the home page rosette and of search.json.
    """
    topics = [p for p in pages if p.blurb]
    owner: dict[str, Page] = {}
    for related in (False, True):
        for page in topics:
            for heading, items in page.groups:
                if heading.startswith("Related: ") == related:
                    for entry in items:
                        owner.setdefault(entry["url"], page)
    # An entry that only a country page lists still needs a place in the figure.
    pairs = [(owner.get(e["url"], topics[-1]), e) for e in everything]
    return sorted(pairs, key=lambda pair: topics.index(pair[0]))


def search_index(pages: list[Page], index: list[tuple[Page, dict]]) -> str:
    """Short keys because every visitor who searches downloads this."""
    return json.dumps({
        "pages": [[p.nav, p.path, len(p.entries), p.hue, p.act] for p in pages],
        "entries": [
            [e["name"], e["url"], e["description"], maker(e), e["entry_type"].capitalize(),
             " ".join([*e.get("tags", []), e["subcategory"]]), page.hue]
            for page, e in index
        ],
    }, ensure_ascii=False, separators=(",", ":"))


def tile_map(countries: list[Page], everything: list[dict]) -> str:
    counts = Counter(country(e) for e in everything)
    unplaced = set(counts) - {name for _, name, _, _ in TILES} - set(SUPRANATIONAL)
    if unplaced:
        raise SystemExit(f"no map tile for: {', '.join(sorted(unplaced))}")
    paths = {p.nav: p.path for p in countries}
    sections = {e["country_or_body"].split("/", 1)[0]: anchor(e["subcategory"])
                for e in sorted(everything, key=lambda e: e["subcategory"], reverse=True)
                if e["subcategory"] == e["country_or_body"]}
    most = max(counts[name] for _, name, _, _ in TILES)
    out = []
    for code, name, col, row in sorted(TILES, key=lambda t: t[1]):
        n = counts[name]
        href = paths.get(name) or (f"national-authorities/#{sections[name]}" if name in sections else "")
        # Square root, so that Germany does not flatten everyone else.
        fill = round((n / most) ** .5 * 100)
        strong = ' class="strong"' if fill >= 70 else ""  # white text
        if not strong:
            fill = round(fill * .75)  # keep dark text readable on the middle tones
        style = f"grid-area:{row}/{col};--fill:{fill}%"
        inner = f'<abbr title="{name}">{code}</abbr><span class="full">{name}</span><span class="count">{n or "none yet"}</span>'
        out.append(f'<li style="{style}"' + (f'><a{strong} href="{href}">{inner}</a></li>' if href and n
                                            else f' class="empty"><span>{inner}</span></li>'))
    return f'<ul class="map">{"".join(out)}</ul>'


def home_body(pages: list[Page], index: list[tuple[Page, dict]], repo: str) -> str:
    regulations = [p for p in pages if p.act]
    topics = [p for p in pages if p.blurb and not p.act]
    countries = [p for p in pages if not p.blurb]
    everything = [e for _, e in index]
    total = len(everything)
    shared = sum(country(e) in SUPRANATIONAL for e in everything)
    gh = f"https://github.com/{repo}"
    notes = "".join(
        f'<li style="--hue:{p.hue}"><a href="{p.path}">{rosette(p.path, len(p.entries))}'
        f'<span class="name">{escape(p.nav)}</span> <span class="act">{escape(p.act)}</span> '
        f'<span class="blurb">{escape(p.blurb)}</span> '
        f'<span class="count">{len(p.entries)} resources</span></a></li>'
        for p in regulations
    )
    return f"""<div class="hero"><div class="wrap"><div class="lead">
<h1>EU cybersecurity regulations, standards and open-source tools</h1>
<p>A free index of {total} resources for working with European cybersecurity rules: official guidance,
technical standards, certification schemes, and the tools that European agencies, universities and
projects publish.</p>
<form class="search" role="search" hidden><label for="q">Search all {total} resources</label>
<input id="q" name="q" type="search" autocomplete="off" spellcheck="false" placeholder="SBOM, incident reporting, BSI">
<p class="status" role="status"></p></form>
<div class="results" hidden></div>
</div>
<figure class="seal">{rosette("home", total, [p.hue for p, _ in index])}
<figcaption>Each line is one resource. Its link has been opened and its content checked:
<a href="{gh}/blob/main/docs/METHODOLOGY.md">see how</a>.</figcaption></figure>
</div></div>
<section class="wrap" id="regulations"><h2>Start from the rule you have to meet</h2>
<ul class="notes">{notes}</ul></section>
<section class="wrap" id="topics"><h2>Or from the field you work in</h2>
{topic_rows(topics, "")}</section>
<section class="wrap countries" id="countries"><div><h2>Find your country</h2>
<p>National law, language and supervisors differ, so {total - shared} resources are filed under the
country that maintains them. The other {shared} come from EU and international bodies and are useful everywhere.</p>
<p>The <a href="national-authorities/">national authorities</a> page lists every agency in one place.</p></div>
{tile_map(countries, everything)}</section>
<section class="data" id="data"><div class="wrap"><div><h2>Take the data with you</h2>
<p>The whole list is free to reuse under CC0, with no attribution required. Corrections and
additions are welcome in the <a href="{gh}">GitHub repository</a>.</p></div>
<p class="downloads"><a href="ecosystem.json" download>Download JSON</a> <a href="ecosystem.yml" download>Download YAML</a></p></div></section>"""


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

    files = {"og.png", "favicon.svg", "ecosystem.json", "ecosystem.yml", *(f.name for f in STATIC.iterdir())}
    page_ids = {path: set(re.findall(r'\bid="([^"]+)"', text)) for path, text in html.items()}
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
            href, _, fragment = href.partition("#")
            target = os.path.normpath(os.path.join("/", path, href.split("?")[0])).lstrip("/")
            page = f"{target}/" if target else ""
            if fragment and page in html and fragment not in page_ids[page]:
                errors.append(f"{path}: dead anchor {href}#{fragment}")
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
    index = home_index(pages, everything)
    html = {"": render(home, home_body(pages, index, args.repo), modified=latest, **common)}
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
        # GitHub serves this at any depth, so every address in it is absolute.
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="robots" content="noindex">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Page not found</title>'
        f'<link rel="icon" href="{base}favicon.svg"><link rel="stylesheet" href="{base}site.css?v={VERSION}">'
        f'<body class="lost"><main><h1>This page does not exist</h1><p>The address may have changed. '
        f'<a href="{base}">Search the index from the home page</a>.</p></main>{rosette("lost", 24)}</body></html>\n',
        encoding="utf-8")
    urls = "".join(f"<url><loc>{base}{p}</loc><lastmod>{dates[p]}</lastmod></url>\n" for p in html)
    (args.out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}</urlset>\n', encoding="utf-8")
    (args.out / "search.json").write_text(search_index(pages, index), encoding="utf-8")
    # google*.html proves site ownership to Search Console and must stay published.
    for source in (ASSETS / "og.png", ASSETS / "favicon.svg", *ASSETS.glob("google*.html"),
                   DATA / "ecosystem.json", DATA / "ecosystem.yml", *STATIC.iterdir()):
        shutil.copy(source, args.out / source.name)
    print(f"wrote {len(html)} pages for {base}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
