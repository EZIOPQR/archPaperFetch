#!/usr/bin/env python3
"""
Fetch paper metadata from DBLP + OpenAlex for top architecture / EDA conferences.

Conferences: ISCA, MICRO, ASPLOS, HPCA, DAC, ICCAD, DATE, ASP-DAC
Years: 2016-2026

Strategy:
  1. For each conf+year, discover all proceedings volumes from DBLP and pull
     every publication record (title, authors, DOI, pages, ee link, type).
  2. Drop the proceedings/editorship rows so only real papers remain.
  3. Batch-look-up DOIs via OpenAlex `filter=doi:...` (50 per call) to attach
     abstract, citation count, topics, open-access info.
  4. Write one JSON file per (conf, year) under data/{conf}/{year}.json.

Re-running the script is safe — completed (conf, year) outputs are skipped
unless --force is supplied.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Iterable

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


def get_json_with_retry(session: "requests.Session", url: str, *, params: dict,
                        timeout: int = 30, attempts: int = 8) -> dict:
    """GET + .json() with retry on SSL/connection/HTTP/empty-body errors."""
    last_exc: Exception | None = None
    for i in range(attempts):
        try:
            r = session.get(url, params=params, timeout=timeout)
            if r.status_code in (429, 500, 502, 503, 504):
                raise RuntimeError(f"HTTP {r.status_code}")
            if not r.content.strip():
                raise RuntimeError("empty body")
            return r.json()
        except (requests.exceptions.SSLError,
                requests.exceptions.ConnectionError,
                requests.exceptions.Timeout,
                requests.exceptions.ChunkedEncodingError,
                requests.exceptions.JSONDecodeError,
                RuntimeError) as exc:
            last_exc = exc
            wait = min(3 * (2 ** i), 60)
            print(f"  ~ retry {i+1}/{attempts} after {type(exc).__name__}: "
                  f"{str(exc)[:80]}; sleeping {wait}s", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError(f"giving up after {attempts} attempts: {last_exc!r}")


ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
LOG_DIR = ROOT / "logs"

# DBLP "venue stream key" — most match the lower-case acronym
CONFERENCES: dict[str, str] = {
    "ISCA": "isca",
    "MICRO": "micro",
    "ASPLOS": "asplos",
    "HPCA": "hpca",
    "DAC": "dac",
    "ICCAD": "iccad",
    "DATE": "date",
    "ASP-DAC": "aspdac",
}

YEARS = list(range(2016, 2027))  # 2016..2026 inclusive
OPENALEX_MAILTO = "minecraftpqr@gmail.com"
DBLP_DELAY = 3.0      # seconds between DBLP calls (server is aggressive)
OPENALEX_DELAY = 0.15
OPENALEX_BATCH = 50   # filter=doi: accepts ~50 values via OR
BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def build_session() -> requests.Session:
    s = requests.Session()
    retry = Retry(
        total=6,
        backoff_factor=1.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET"]),
    )
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.headers["User-Agent"] = BROWSER_UA
    return s


# ---------------------------------------------------------------------------
# DBLP
# ---------------------------------------------------------------------------

def dblp_toc_hits(session: requests.Session, conf_key: str, toc_key: str) -> list[dict]:
    """Return every hit for one proceedings TOC (paginated)."""
    out: list[dict] = []
    page = 0
    h = 1000
    while True:
        params = {
            "q": f"toc:db/conf/{conf_key}/{toc_key}.bht:",
            "format": "json",
            "h": h,
            "f": page * h,
        }
        data = get_json_with_retry(session, "https://dblp.org/search/publ/api",
                                   params=params, timeout=45)
        time.sleep(DBLP_DELAY)
        result = data.get("result", {})
        hits = result.get("hits", {})
        total = int(hits.get("@total", 0))
        page_hits = hits.get("hit", []) or []
        out.extend(page_hits)
        if len(out) >= total or not page_hits:
            break
        page += 1
        if page > 20:
            break  # safety
    return out


def discover_all_proceedings(session: requests.Session,
                             conf_key: str) -> dict[int, list[dict]]:
    """
    Pull every Editorship record for a conference stream and group by the
    conference *edition* year (we re-derive year from the title, since some
    multi-volume proceedings are published in different DBLP years than the
    conference they belong to — e.g. ASPLOS 2023 Vol 1 lives under year=2022).
    Returns {edition_year: [{"toc_key": str, "dblp_year": int,
                             "title": str, "key": str}, ...]}.
    """
    import re
    by_edition: dict[int, list[dict]] = {}
    page = 0
    h = 1000
    while True:
        params = {
            "q": f"stream:streams/conf/{conf_key}: type:Editorship:",
            "format": "json",
            "h": h,
            "f": page * h,
        }
        data = get_json_with_retry(session, "https://dblp.org/search/publ/api",
                                   params=params, timeout=45)
        time.sleep(DBLP_DELAY)
        hits = data.get("result", {}).get("hits", {})
        total = int(hits.get("@total", 0))
        rows = hits.get("hit", []) or []
        for hit in rows:
            info = hit.get("info") or {}
            key = info.get("key") or ""
            if not key.startswith(f"conf/{conf_key}/"):
                continue
            suffix = key.rsplit("/", 1)[-1]
            # DBLP TOC file naming: db/conf/{conf}/{conf}{suffix}.bht where
            # the editorship key has the suffix without the conf prefix (newer
            # style: "2023" or "2023-2"). Older entries embed the conf name
            # already (e.g. "isca2023"); guard against double-prefixing.
            if suffix.startswith(conf_key):
                toc_key = suffix
            else:
                toc_key = f"{conf_key}{suffix}"
            dblp_year = int(info.get("year") or 0) if (info.get("year") or "").isdigit() else 0
            title = info.get("title") or ""
            # Try to read the edition year from the title (e.g. "ASPLOS 2023").
            edition_year = dblp_year
            m = re.search(rf"\b{conf_key.upper()}\D{{0,4}}(20\d{{2}})\b", title)
            if not m:
                m = re.search(r"\b(20\d{2})\b", title)
            if m:
                edition_year = int(m.group(1))
            by_edition.setdefault(edition_year, []).append({
                "toc_key": toc_key,
                "dblp_year": dblp_year,
                "title": title,
                "key": key,
            })
        if not rows or len(rows) + page * h >= total:
            break
        page += 1
        if page > 5:
            break
    return by_edition


def normalize_dblp_paper(hit: dict, conf: str, year: int, toc_key: str) -> dict | None:
    info = hit.get("info", {}) or {}
    paper_type = info.get("type") or ""
    # Skip the proceedings/editor rows (these have type "Editorship")
    if "editor" in paper_type.lower():
        return None
    if (info.get("title") or "").strip().lower() in {
        "front matter.", "proceedings of"
    }:
        return None
    authors_block = info.get("authors") or {}
    authors_raw = authors_block.get("author") or []
    if isinstance(authors_raw, dict):
        authors_raw = [authors_raw]
    authors = []
    for a in authors_raw:
        if isinstance(a, str):
            authors.append({"name": a, "pid": None})
        else:
            authors.append({
                "name": a.get("text") or a.get("#text") or "",
                "pid": a.get("@pid"),
            })

    doi = info.get("doi")
    ee = info.get("ee")
    if not doi and ee and "doi.org/" in ee:
        doi = ee.split("doi.org/", 1)[1]

    return {
        "conference": conf,
        "year": year,
        "toc_key": toc_key,
        "dblp_key": info.get("key"),
        "dblp_url": info.get("url"),
        "title": (info.get("title") or "").rstrip("."),
        "authors": authors,
        "venue": info.get("venue"),
        "pages": info.get("pages"),
        "doi": doi,
        "ee": ee,
        "type": paper_type,
        "access": info.get("access"),
        # placeholders filled in by enrich_with_openalex
        "abstract": None,
        "openalex_id": None,
        "cited_by_count": None,
        "topics": None,
        "concepts": None,
        "open_access": None,
        "language": None,
        "publication_date": None,
    }


# ---------------------------------------------------------------------------
# OpenAlex
# ---------------------------------------------------------------------------

def reconstruct_abstract(inv: dict | None) -> str | None:
    if not inv:
        return None
    positions: dict[int, str] = {}
    for word, idxs in inv.items():
        for i in idxs:
            positions[i] = word
    return " ".join(positions[i] for i in sorted(positions)) or None


def openalex_lookup(session: requests.Session, dois: list[str]) -> dict[str, dict]:
    """Map lowercased DOI -> OpenAlex work record."""
    out: dict[str, dict] = {}
    if not dois:
        return out
    for start in range(0, len(dois), OPENALEX_BATCH):
        chunk = [d.lower() for d in dois[start:start + OPENALEX_BATCH] if d]
        if not chunk:
            continue
        params = {
            "filter": "doi:" + "|".join(chunk),
            "per-page": str(len(chunk)),
            "mailto": OPENALEX_MAILTO,
            "select": ",".join([
                "id", "doi", "title", "publication_date", "language",
                "cited_by_count", "abstract_inverted_index", "topics",
                "concepts", "open_access", "primary_location",
            ]),
        }
        try:
            data = get_json_with_retry(session, "https://api.openalex.org/works",
                                       params=params, timeout=45)
        except Exception as exc:  # noqa: BLE001
            print(f"  ! openalex giving up on chunk: {exc}", file=sys.stderr)
            continue
        time.sleep(OPENALEX_DELAY)
        for w in data.get("results", []) or []:
            doi = (w.get("doi") or "").lower().replace("https://doi.org/", "")
            if doi:
                out[doi] = w
    return out


def attach_openalex(papers: list[dict], session: requests.Session) -> None:
    dois = [p["doi"] for p in papers if p.get("doi")]
    works = openalex_lookup(session, dois)
    for p in papers:
        doi = (p.get("doi") or "").lower()
        if not doi or doi not in works:
            continue
        w = works[doi]
        p["openalex_id"] = w.get("id")
        p["abstract"] = reconstruct_abstract(w.get("abstract_inverted_index"))
        p["cited_by_count"] = w.get("cited_by_count")
        p["language"] = w.get("language")
        p["publication_date"] = w.get("publication_date")
        p["open_access"] = w.get("open_access")
        topics = w.get("topics") or []
        p["topics"] = [
            {
                "id": t.get("id"),
                "name": t.get("display_name"),
                "score": t.get("score"),
                "subfield": (t.get("subfield") or {}).get("display_name"),
                "field": (t.get("field") or {}).get("display_name"),
            }
            for t in topics
        ]
        concepts = w.get("concepts") or []
        p["concepts"] = [
            {"id": c.get("id"), "name": c.get("display_name"), "score": c.get("score")}
            for c in concepts[:10]
        ]


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------

def process_year(session: requests.Session, conf_name: str, conf_key: str,
                 year: int, force: bool,
                 volumes: list[dict] | None = None) -> dict:
    out_path = DATA_DIR / conf_key / f"{year}.json"
    if out_path.exists() and not force:
        prev = json.loads(out_path.read_text())
        return {
            "conference": conf_name,
            "year": year,
            "papers": len(prev.get("papers", [])),
            "status": "skipped (exists)",
        }

    print(f"[{conf_name} {year}] {len(volumes or [])} volume(s)", flush=True)
    toc_keys = [v["toc_key"] for v in (volumes or [])]
    if not toc_keys:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps({
            "conference": conf_name,
            "dblp_key": conf_key,
            "year": year,
            "toc_keys": [],
            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "papers": [],
        }, indent=2, ensure_ascii=False))
        return {"conference": conf_name, "year": year, "papers": 0,
                "status": "no proceedings"}

    papers: list[dict] = []
    for toc_key in toc_keys:
        print(f"  - fetching {toc_key}", flush=True)
        hits = dblp_toc_hits(session, conf_key, toc_key)
        for hit in hits:
            norm = normalize_dblp_paper(hit, conf_name, year, toc_key)
            if norm:
                papers.append(norm)

    # De-dup by DBLP key in case of overlap
    seen = set()
    unique = []
    for p in papers:
        k = p.get("dblp_key") or (p.get("title"), p.get("toc_key"))
        if k in seen:
            continue
        seen.add(k)
        unique.append(p)
    papers = unique

    print(f"  - {len(papers)} papers; enriching via OpenAlex...", flush=True)
    attach_openalex(papers, session)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "conference": conf_name,
        "dblp_key": conf_key,
        "year": year,
        "toc_keys": toc_keys,
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "paper_count": len(papers),
        "with_doi": sum(1 for p in papers if p.get("doi")),
        "with_abstract": sum(1 for p in papers if p.get("abstract")),
        "papers": papers,
    }
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False))
    return {
        "conference": conf_name,
        "year": year,
        "papers": len(papers),
        "with_doi": payload["with_doi"],
        "with_abstract": payload["with_abstract"],
        "status": "ok",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--conferences", nargs="*", default=list(CONFERENCES),
                        help="Subset of conferences to fetch.")
    parser.add_argument("--years", nargs="*", type=int, default=YEARS,
                        help="Years to fetch (default 2016-2026).")
    parser.add_argument("--force", action="store_true",
                        help="Re-fetch even if output exists.")
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    session = build_session()
    summary: list[dict] = []
    for conf_name in args.conferences:
        conf_key = CONFERENCES.get(conf_name)
        if not conf_key:
            print(f"unknown conf {conf_name!r}; skipping", file=sys.stderr)
            continue
        print(f"[{conf_name}] discovering all proceedings...", flush=True)
        try:
            by_edition = discover_all_proceedings(session, conf_key)
        except Exception as exc:  # noqa: BLE001
            print(f"  !! discovery failed: {exc}", file=sys.stderr)
            for year in args.years:
                summary.append({"conference": conf_name, "year": year,
                                "status": f"discovery error: {exc!r}"})
            continue
        for year in args.years:
            volumes = by_edition.get(year) or []
            try:
                row = process_year(session, conf_name, conf_key, year,
                                   args.force, volumes=volumes)
            except Exception as exc:  # noqa: BLE001
                row = {"conference": conf_name, "year": year,
                       "status": f"error: {exc!r}"}
                print(f"  !! {exc}", file=sys.stderr)
            summary.append(row)
            print(f"  => {row}", flush=True)

    summary_path = LOG_DIR / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"summary written to {summary_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
