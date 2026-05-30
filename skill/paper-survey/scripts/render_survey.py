#!/usr/bin/env python3
"""
Render a paper-survey Markdown report deterministically.

Inputs
------
--hits        JSONL file produced by `search.py --json` (one paper per line).
--decisions   JSON file produced by the surveyor agent:
              {
                "topic": "<original user topic>",
                "groups": [["rram","reram","memristor"], ["llm","language","nlp"]],
                "category_order": ["Cat A", "Cat B", ...],   # main agent's chosen order
                "decisions": [
                  {"i": 0, "relevant": true,  "category": "Cat A"},
                  {"i": 1, "relevant": false, "category": null},
                  ...
                ],
                "conf_filter": ["ISCA", "MICRO"],            # optional, for header
                "year_from": 2020,                            # optional, for header
                "year_to": 2026                               # optional, for header
              }
--out         Output Markdown path.

The script bolds every case-insensitive occurrence of every group keyword
inside titles and abstracts. The agent never re-types abstract text, so there
is no hallucination risk: the rendered Markdown is byte-equivalent to the
abstract field on disk except for the **bold** wrappers.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

OTHER = "其他"
DROPPED = "已剔除（疑似不相关）"


def load_jsonl(path: Path) -> list[dict]:
    out: list[dict] = []
    with path.open() as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def bold_keywords(text: str, terms: list[str]) -> str:
    """Wrap every case-insensitive match of any term in **bold**.
    Existing ** in the text is escaped first to avoid breaking the markup."""
    if not text:
        return ""
    safe = text.replace("**", "\\*\\*")
    if not terms:
        return safe
    parts = sorted({t for t in terms if t}, key=len, reverse=True)
    pattern = re.compile("|".join(re.escape(p) for p in parts), re.IGNORECASE)
    return pattern.sub(lambda m: f"**{m.group(0)}**", safe)


def render(hits: list[dict], decisions: dict, out: Path) -> dict:
    topic = decisions.get("topic") or "(no topic)"
    groups: list[list[str]] = decisions.get("groups") or []
    flat_terms = sorted({t for g in groups for t in g}, key=len, reverse=True)
    category_order: list[str] = list(decisions.get("category_order") or [])
    decision_list = decisions.get("decisions") or []

    by_index: dict[int, dict] = {d["i"]: d for d in decision_list}
    if len(by_index) != len(hits):
        print(f"warning: {len(hits)} hits but decisions for {len(by_index)} "
              f"papers", file=sys.stderr)

    # Bucket papers by category
    buckets: dict[str, list[int]] = {c: [] for c in category_order}
    buckets.setdefault(OTHER, [])
    buckets.setdefault(DROPPED, [])
    relevant_categories: set[str] = set(category_order)

    for i, paper in enumerate(hits):
        dec = by_index.get(i)
        if dec is None:
            buckets[OTHER].append(i)
            continue
        if not dec.get("relevant", True):
            buckets[DROPPED].append(i)
            continue
        cat = (dec.get("category") or "").strip()
        if not cat or cat not in relevant_categories:
            buckets[OTHER].append(i)
        else:
            buckets[cat].append(i)

    # Number footnotes globally in the order they first appear
    ordered_section_names: list[str] = []
    for name in category_order:
        if buckets.get(name):
            ordered_section_names.append(name)
    if buckets.get(OTHER):
        ordered_section_names.append(OTHER)
    if buckets.get(DROPPED):
        ordered_section_names.append(DROPPED)

    fn_number: dict[int, int] = {}
    counter = 1
    for name in ordered_section_names:
        for idx in buckets[name]:
            fn_number[idx] = counter
            counter += 1

    # Build markdown
    lines: list[str] = []
    lines.append(f"# 综述：{topic}")
    lines.append("")
    if groups:
        rendered_groups = [" | ".join(f"`{t}`" for t in g) for g in groups]
        lines.append("**关键词组**：" + " ∧ ".join(rendered_groups))
    if decisions.get("conf_filter"):
        lines.append("**会议**：" + ", ".join(decisions["conf_filter"]))
    if decisions.get("year_from") or decisions.get("year_to"):
        yf = decisions.get("year_from") or ""
        yt = decisions.get("year_to") or ""
        lines.append(f"**年份**：{yf}–{yt}")
    relevant_count = sum(len(buckets[n]) for n in ordered_section_names
                         if n != DROPPED)
    lines.append(
        f"**命中** {len(hits)} 篇 · **相关** {relevant_count} 篇 · "
        f"**类目** {len([n for n in ordered_section_names if n not in (OTHER, DROPPED)])}"
    )
    lines.append("")

    for sec_idx, name in enumerate(ordered_section_names, 1):
        idxs = buckets[name]
        if not idxs:
            continue
        if name in (OTHER, DROPPED):
            lines.append(f"## {name}")
        else:
            lines.append(f"## {sec_idx}. {name}（{len(idxs)} 篇）")
        lines.append("")
        for idx in idxs:
            paper = hits[idx]
            title = bold_keywords(paper.get("title") or "", flat_terms)
            n = fn_number[idx]
            lines.append(f"- {title} [^{n}]")
        lines.append("")

    # Footnotes
    lines.append("---")
    lines.append("")
    for name in ordered_section_names:
        for idx in buckets[name]:
            paper = hits[idx]
            n = fn_number[idx]
            title_b = bold_keywords(paper.get("title") or "", flat_terms)
            authors = ", ".join(paper.get("authors") or [])
            doi = paper.get("doi") or ""
            doi_part = f" · doi:[{doi}](https://doi.org/{doi})" if doi else ""
            cites = paper.get("cited_by_count")
            cite_part = f" · {cites} citations" if cites else ""
            # Keep only the venue tag bold so it doesn't conflict with the
            # bold spans inside the (possibly already-highlighted) title.
            header = (
                f"[^{n}]: **[{paper.get('conference')} {paper.get('year')}]** "
                f"{title_b} — {authors}{doi_part}{cite_part}"
            )
            lines.append(header)
            abstract = paper.get("abstract")
            if abstract:
                # Each non-empty line of the blockquote must start with `> `
                # at the standard 4-space footnote-continuation indent.
                body = bold_keywords(abstract, flat_terms)
                # Collapse newlines into one paragraph blockquote
                body = re.sub(r"\s+", " ", body).strip()
                lines.append(f"    > {body}")
            else:
                lines.append("    > *（摘要缺失）*")
            lines.append("")

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")

    return {
        "out": str(out),
        "total_hits": len(hits),
        "relevant": relevant_count,
        "categories": {n: len(buckets[n]) for n in ordered_section_names},
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hits", required=True, type=Path)
    ap.add_argument("--decisions", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()

    hits = load_jsonl(args.hits)
    decisions = json.loads(args.decisions.read_text())
    stats = render(hits, decisions, args.out)
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
