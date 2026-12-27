#!/usr/bin/env python3
"""Fetch every URL in the list and report the ones that no longer resolve.

Run:  python scripts/check_links.py [--only <category-slug>] [--concurrency 8]
      python scripts/check_links.py --json report.json
      python scripts/check_links.py --changed-since origin/main

A HEAD request is tried first; hosts that reject HEAD are retried with a ranged
GET. Agency sites frequently sit behind bot protection, so 403 and 405 are
reported separately from genuine breakage and do not fail the run. A host that
does not answer at all is tried a second time before it counts as broken.

Pull requests use --changed-since, so a contributor is only asked about the URLs
they added or changed. The weekly run covers the whole list.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path
from dataclasses import asdict, dataclass

# Runnable from anywhere: CONTRIBUTING tells contributors to use
# `python scripts/validate.py` from the repo root, which puts the repo root on
# sys.path rather than this directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import httpx
import yaml

from common import ROOT, load_all

# Several agency sites (bsi.bund.de, ccn-cert.cni.es) answer a bare HEAD with a
# 400 or 500 and serve the same URL over GET, so a browser UA plus a GET retry is
# the difference between a clean report and a wall of false failures.
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)
# Not breakage: the resource is there, the crawler is being turned away.
# 455 is not a registered code; ciras.enisa.europa.eu returns it to CI runners.
SOFT_STATUSES = {401, 403, 405, 406, 429, 455}

# Some national agencies serve certificates from their own state CA - Spain's
# FNMT-RCM, for instance - whose root is absent from the default trust bundle
# even though the chain is valid for anyone who trusts that CA. Worth reporting,
# not worth failing a build over.
TLS_MARKERS = ("certificate", "ssl", "tls")

RETRY_DELAY = 5.0  # seconds before giving an unresponsive host its second chance


@dataclass
class Result:
    name: str
    url: str
    category: str
    status: int | None
    note: str
    final_url: str = ""

    @property
    def redirected(self) -> bool:
        """True when the listed URL is not where the content actually lives.

        Two spellings of one ENISA page slipped in as separate entries before
        this check existed, so an uncanonical URL is worth surfacing.
        """
        return bool(self.final_url) and self.final_url.rstrip("/") != self.url.rstrip("/")

    @property
    def state(self) -> str:
        if self.status is not None and 200 <= self.status < 400:
            return "ok"
        if self.status in SOFT_STATUSES:
            return "blocked"
        if any(marker in self.note.lower() for marker in TLS_MARKERS):
            return "untrusted-tls"
        return "broken"


def urls_at(ref: str) -> set[str]:
    """Every URL listed in data/resources/ at a git revision."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=ROOT, check=True, capture_output=True, text=True, encoding="utf-8"
        ).stdout

    urls: set[str] = set()
    for path in git("ls-tree", "--name-only", ref, "data/resources/").splitlines():
        doc = yaml.safe_load(git("show", f"{ref}:{path}")) or {}
        urls.update(entry["url"] for entry in doc.get("entries") or [])
    return urls


async def check(client: httpx.AsyncClient, entry: dict, category: str, sem: asyncio.Semaphore) -> Result:
    result = await attempt(client, entry, category, sem)
    if result.status is None and result.state == "broken":
        await asyncio.sleep(RETRY_DELAY)
        result = await attempt(client, entry, category, sem)
    return result


async def attempt(client: httpx.AsyncClient, entry: dict, category: str, sem: asyncio.Semaphore) -> Result:
    url = entry["url"]
    async with sem:
        for method in ("HEAD", "GET"):
            try:
                headers = {"Range": "bytes=0-2047"} if method == "GET" else {}
                response = await client.request(method, url, headers=headers)
            except httpx.HTTPError as exc:
                if method == "GET":
                    detail = f"{type(exc).__name__}: {exc}"[:200]
                    return Result(entry["name"], url, category, None, detail)
                continue
            if method == "HEAD" and not (200 <= response.status_code < 400):
                continue  # retry over GET before believing a HEAD failure
            return Result(
                entry["name"], url, category, response.status_code, "", str(response.url)
            )
    return Result(entry["name"], url, category, None, "unreachable")


async def run(only: str | None, concurrency: int, known: set[str]) -> list[Result]:
    categories, entries_by_slug = load_all()
    targets = [
        (entry, c.name)
        for c in categories
        if only in (None, c.slug)
        for entry in entries_by_slug[c.slug]
        if entry["url"] not in known
    ]
    sem = asyncio.Semaphore(concurrency)
    limits = httpx.Limits(max_connections=concurrency)
    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=httpx.Timeout(30.0, connect=15.0),
        headers={"User-Agent": UA},
        limits=limits,
        verify=True,
    ) as client:
        return await asyncio.gather(*(check(client, e, c, sem) for e, c in targets))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="limit to one category slug")
    parser.add_argument(
        "--changed-since", metavar="REF", help="only check URLs that are not in the list at this git revision"
    )
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--json", dest="json_out", help="write the full report here")
    parser.add_argument(
        "--fail-on-blocked", action="store_true", help="treat 403/405 as failures too"
    )
    args = parser.parse_args()

    known = urls_at(args.changed_since) if args.changed_since else set()
    results = asyncio.run(run(args.only, args.concurrency, known))
    broken = [r for r in results if r.state == "broken"]
    blocked = [r for r in results if r.state == "blocked"]
    untrusted = [r for r in results if r.state == "untrusted-tls"]

    redirected = [r for r in results if r.state == "ok" and r.redirected]
    for r in sorted(redirected, key=lambda r: r.url):
        print(f"redirect      {r.name}\n              {r.url}\n           -> {r.final_url}")
    for r in sorted(blocked, key=lambda r: r.url):
        print(f"blocked  {r.status or r.note:>12}  {r.name} - {r.url}")
    for r in sorted(untrusted, key=lambda r: r.url):
        print(f"tls      {r.name} - {r.url}\n         {r.note}")
    for r in sorted(broken, key=lambda r: r.url):
        print(f"BROKEN   {r.status or r.note:>12}  {r.name} - {r.url}")

    print(
        f"\n{len(results)} links: {len(results) - len(broken) - len(blocked)} ok, "
        f"{len(blocked)} blocked by bot protection, {len(broken)} broken, "
        f"{len(redirected)} not canonical"
    )

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(
                [{**asdict(r), "state": r.state, "redirected": r.redirected} for r in results],
                f,
                indent=2,
            )

    if broken:
        return 1
    return 1 if (args.fail_on_blocked and blocked) else 0


if __name__ == "__main__":
    sys.exit(main())
