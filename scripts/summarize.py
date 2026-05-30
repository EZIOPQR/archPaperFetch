#!/usr/bin/env python3
"""Generate a coverage matrix from data/{conf}/{year}.json files."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

CONFS = ["ISCA", "MICRO", "ASPLOS", "HPCA", "DAC", "ICCAD", "DATE", "ASP-DAC"]
CONF_KEYS = {
    "ISCA": "isca", "MICRO": "micro", "ASPLOS": "asplos", "HPCA": "hpca",
    "DAC": "dac", "ICCAD": "iccad", "DATE": "date", "ASP-DAC": "aspdac",
}
YEARS = list(range(2016, 2027))


def main() -> None:
    rows: list[str] = []
    header = "Conf       | " + " | ".join(str(y) for y in YEARS) + " | total"
    rows.append(header)
    rows.append("-" * len(header))

    grand_papers = 0
    grand_abs = 0
    per_year_papers: dict[int, int] = {y: 0 for y in YEARS}

    for conf in CONFS:
        key = CONF_KEYS[conf]
        cells: list[str] = []
        total = 0
        for y in YEARS:
            f = DATA / key / f"{y}.json"
            if not f.exists():
                cells.append("   -")
                continue
            try:
                d = json.loads(f.read_text())
            except Exception:
                cells.append(" err")
                continue
            n = d.get("paper_count") or len(d.get("papers") or [])
            wa = d.get("with_abstract")
            if wa is None:
                wa = sum(1 for p in d.get("papers", []) if p.get("abstract"))
            total += n
            per_year_papers[y] += n
            grand_papers += n
            grand_abs += wa
            cells.append(f"{n:4d}")
        rows.append(f"{conf:10s} | " + " | ".join(cells) + f" | {total:5d}")

    rows.append("-" * len(header))
    rows.append(
        f"per-year   | "
        + " | ".join(f"{per_year_papers[y]:4d}" for y in YEARS)
        + f" | {grand_papers:5d}"
    )
    rows.append("")
    rows.append(f"Total papers: {grand_papers}")
    rows.append(f"Total with abstract: {grand_abs} "
                f"({100 * grand_abs / max(1, grand_papers):.1f}%)")
    print("\n".join(rows))


if __name__ == "__main__":
    main()
