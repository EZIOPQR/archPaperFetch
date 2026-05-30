#!/usr/bin/env python3
"""
Second-pass enrichment for papers whose first pass produced no abstract.

For each paper missing an abstract, query OpenAlex with the title as a search
term and the conference year as a filter. Pick the top result if it looks like
a strong match (title similarity > 0.85) and copy its DOI / abstract /
citations / topics into the record.

Run after fetch.py. Idempotent: it only touches papers that still lack an
abstract.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from difflib import SequenceMatcher
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
OPENALEX_MAILTO = "minecraftpqr@gmail.com"
DELAY = 0.15


def reconstruct_abstract(inv):
    if not inv:
        return None
    positions = {}
    for w, idxs in inv.items():
        for i in idxs:
            positions[i] = w
    return " ".join(positions[i] for i in sorted(positions)) or None


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).strip()


def similar(a: str, b: str) -> float:
    return SequenceMatcher(None, norm(a), norm(b)).ratio()


def search_openalex(session: requests.Session, title: str, year: int) -> dict | None:
    params = {
        "search": title[:200],
        "filter": f"publication_year:{year}",
        "per-page": "3",
        "mailto": OPENALEX_MAILTO,
        "select": ",".join([
            "id", "doi", "title", "publication_date", "language",
            "cited_by_count", "abstract_inverted_index", "topics",
            "concepts", "open_access",
        ]),
    }
    for attempt in range(5):
        try:
            r = session.get("https://api.openalex.org/works",
                            params=params, timeout=30)
            if r.status_code != 200:
                time.sleep(2)
                continue
            data = r.json()
        except Exception as exc:  # noqa: BLE001
            print(f"  ! search error {exc!r}; retrying", file=sys.stderr)
            time.sleep(2 ** attempt)
            continue
        for cand in data.get("results", []):
            cand_title = cand.get("title") or ""
            score = similar(title, cand_title)
            if score >= 0.85:
                return cand
        return None
    return None


def patch_record(paper: dict, work: dict) -> None:
    paper["openalex_id"] = work.get("id")
    paper["abstract"] = reconstruct_abstract(work.get("abstract_inverted_index"))
    if not paper.get("doi"):
        d = (work.get("doi") or "").replace("https://doi.org/", "")
        if d:
            paper["doi"] = d
    paper["cited_by_count"] = work.get("cited_by_count")
    paper["language"] = work.get("language")
    paper["publication_date"] = work.get("publication_date")
    paper["open_access"] = work.get("open_access")
    paper["topics"] = [
        {
            "id": t.get("id"),
            "name": t.get("display_name"),
            "score": t.get("score"),
            "subfield": (t.get("subfield") or {}).get("display_name"),
            "field": (t.get("field") or {}).get("display_name"),
        }
        for t in (work.get("topics") or [])
    ]
    paper["concepts"] = [
        {"id": c.get("id"), "name": c.get("display_name"), "score": c.get("score")}
        for c in (work.get("concepts") or [])[:10]
    ]


def process_file(path: Path, session: requests.Session) -> dict:
    data = json.loads(path.read_text())
    papers = data.get("papers", [])
    targets = [p for p in papers if not p.get("abstract")]
    patched = 0
    for i, p in enumerate(targets, 1):
        title = p.get("title") or ""
        if not title:
            continue
        year = int(p.get("year") or data.get("year") or 0)
        work = search_openalex(session, title, year)
        time.sleep(DELAY)
        if not work:
            continue
        patch_record(p, work)
        patched += 1
        if patched % 25 == 0:
            print(f"    .. {patched}/{len(targets)} patched in {path.name}",
                  flush=True)

    data["with_doi"] = sum(1 for p in papers if p.get("doi"))
    data["with_abstract"] = sum(1 for p in papers if p.get("abstract"))
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    return {
        "file": str(path.relative_to(ROOT)),
        "targets": len(targets),
        "patched": patched,
        "with_abstract": data["with_abstract"],
        "paper_count": data.get("paper_count"),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-missing", type=int, default=3,
                        help="Skip files with fewer than this many missing abstracts.")
    parser.add_argument("files", nargs="*",
                        help="Specific files to process (default: all data/*.json).")
    args = parser.parse_args()

    if args.files:
        paths = [Path(f).resolve() for f in args.files]
    else:
        paths = sorted(DATA.rglob("*.json"))

    session = requests.Session()
    session.headers["User-Agent"] = BROWSER_UA

    results = []
    for p in paths:
        try:
            d = json.loads(p.read_text())
        except Exception:
            continue
        missing = (d.get("paper_count") or 0) - (d.get("with_abstract") or 0)
        if missing < args.min_missing:
            continue
        print(f"[{p.relative_to(ROOT)}] {missing} missing abstracts; backfilling...",
              flush=True)
        results.append(process_file(p, session))
        r = results[-1]
        print(f"  => patched {r['patched']}/{r['targets']}; "
              f"now {r['with_abstract']}/{r['paper_count']} have abstracts",
              flush=True)

    (ROOT / "logs" / "backfill.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False))
    print(f"backfill summary written to logs/backfill.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
