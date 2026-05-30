# paperFetch

Paper metadata for 8 architecture / EDA conferences over the past 11 years
(2016–2026), pulled from **DBLP** and enriched with **OpenAlex**.

## Conferences

ISCA, MICRO, ASPLOS, HPCA, DAC, ICCAD, DATE, ASP-DAC

## Layout

```
data/
  isca/2016.json ... 2026.json
  micro/...
  asplos/...
  hpca/...
  dac/...
  iccad/...
  date/...
  aspdac/...
scripts/
  fetch.py       — DBLP discovery + OpenAlex DOI enrichment
  backfill.py    — second-pass title-search enrichment for papers missing abstracts
  summarize.py   — print a coverage matrix
logs/
  fetch.log, backfill.log, summary.json, backfill.json
```

Each `{conf}/{year}.json` looks like:

```json
{
  "conference": "ASPLOS",
  "dblp_key": "asplos",
  "year": 2023,
  "toc_keys": ["asplos2023-1", "asplos2023-2", "asplos2023-3", "asplos2023-4"],
  "fetched_at": "2026-05-29T...Z",
  "paper_count": 153,
  "with_doi": 153,
  "with_abstract": 153,
  "papers": [
    {
      "conference": "ASPLOS",
      "year": 2023,
      "toc_key": "asplos2023-2",
      "dblp_key": "conf/asplos/...",
      "dblp_url": "https://dblp.org/rec/conf/asplos/...",
      "title": "...",
      "authors": [{"name": "...", "pid": "..."}, ...],
      "venue": "ASPLOS",
      "pages": "...",
      "doi": "10.1145/...",
      "ee": "https://doi.org/...",
      "type": "Conference and Workshop Papers",
      "access": "closed",
      "abstract": "...",
      "openalex_id": "https://openalex.org/W...",
      "cited_by_count": 24,
      "topics": [
        {"id": "...", "name": "...", "score": 0.93,
         "subfield": "...", "field": "..."}
      ],
      "concepts": [...],
      "open_access": {"is_oa": true, "oa_url": "...", "any_repository_has_fulltext": true},
      "language": "en",
      "publication_date": "2023-03-25"
    }
  ]
}
```

## How it was built

1. **Volume discovery**: for each conference, one DBLP query returns every
   `Editorship` record across all years. The record `key` (e.g.
   `conf/asplos/2023-2`) is mapped to a TOC file name (e.g. `asplos2023-2`).
   This correctly handles multi-volume proceedings (ASPLOS 2023–2026) and
   the case where a sub-volume is published in a different DBLP year than
   the conference edition (ASPLOS 2023 Vol 1 lives under DBLP year=2022).
2. **Paper fetch**: per TOC, the DBLP search API is paginated with
   `q=toc:db/conf/{conf}/{toc}.bht:`. Editorship rows are dropped; the rest
   are normalized into the paper records above.
3. **Enrichment via DOI**: collected DOIs are batched 50 at a time into
   OpenAlex `?filter=doi:...` to attach abstract (reconstructed from the
   inverted index), citation count, topics/concepts, open-access info,
   language, and publication date.
4. **Backfill via title**: any paper still missing an abstract gets a title
   search against OpenAlex with `filter=publication_year:{y}`. The top
   candidate is accepted if its title similarity to the DBLP title is
   ≥ 0.85.

DBLP throttles aggressively (TLS resets after burst traffic), so the fetcher
uses a browser User-Agent, ~3 s between calls, and exponential-backoff retry
on SSL / connection / empty-body / 5xx / 429 / JSONDecodeError.

## Coverage

Total: **13,178 papers**, **99.8% with DOI**, **98.0% with abstract**.

```
Conf       | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 | total
-----------------------------------------------------------------------------------------------
ISCA       |   57 |   54 |   64 |   62 |   82 |   81 |   73 |   84 |   87 |  135 |    0 |   779
MICRO      |   62 |   61 |   74 |   80 |   82 |   94 |   83 |  101 |  115 |  123 |    0 |   875
ASPLOS     |   57 |   58 |   57 |   76 |   88 |   75 |   80 |  153 |  198 |  179 |  155 |  1176
HPCA       |   57 |   55 |   62 |   56 |   54 |   69 |   85 |   94 |   81 |  121 |  122 |   856
DAC        |  174 |  177 |  179 |  240 |  260 |  245 |  246 |  322 |  370 |  456 |    0 |  2669
ICCAD      |  133 |  148 |  135 |  133 |  170 |  153 |  164 |  200 |  239 |  311 |    0 |  1786
DATE       |  307 |  337 |  311 |  329 |  324 |  358 |  282 |  324 |  379 |  425 |    0 |  3376
ASP-DAC    |  134 |  152 |  138 |  130 |  114 |  152 |  121 |  127 |  157 |  222 |  214 |  1661
```

2026 cells are 0 for conferences whose proceedings aren't out yet by
2026-05-29 (ISCA, MICRO, DAC, ICCAD, DATE). HPCA, ASPLOS, ASP-DAC 2026 have
already published. MICRO 2025 has only ~25% abstract coverage because
OpenAlex is still ingesting the proceedings.

## Reproducing

```sh
python3 -m venv .venv
.venv/bin/pip install requests
.venv/bin/python3 scripts/fetch.py        # ~25 min full run
.venv/bin/python3 scripts/backfill.py     # ~6 min for missing abstracts
.venv/bin/python3 scripts/summarize.py
```

Re-runs skip years that already have output; pass `--force` to refetch.
