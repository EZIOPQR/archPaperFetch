#!/usr/bin/env python3
"""
Search the local paper dataset.

Examples:
  scripts/search.py "attention"                     # substring in title + abstract
  scripts/search.py "graph neural" --field title    # title only
  scripts/search.py "rowhammer" --field abstract
  scripts/search.py "transformer" "inference"       # AND of keywords
  scripts/search.py "atention" --fuzzy              # tolerate typos
  scripts/search.py "llm" --conf ISCA MICRO --from 2023
  scripts/search.py "compiler" --regex              # regex against text
  scripts/search.py "cache" --json > hits.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

USE_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


class C:
    RESET = "\033[0m" if USE_COLOR else ""
    BOLD = "\033[1m" if USE_COLOR else ""
    DIM = "\033[2m" if USE_COLOR else ""
    NUM = "\033[38;5;245m" if USE_COLOR else ""        # grey index
    VENUE = "\033[1;36m" if USE_COLOR else ""          # cyan bold
    CITES = "\033[38;5;76m" if USE_COLOR else ""       # green
    TITLE = "\033[1;97m" if USE_COLOR else ""          # bright white bold
    AUTHOR = "\033[38;5;250m" if USE_COLOR else ""     # light grey
    LABEL = "\033[38;5;244m" if USE_COLOR else ""      # mid grey
    DOI = "\033[38;5;39m" if USE_COLOR else ""         # blue
    ABSTRACT = "\033[37m" if USE_COLOR else ""         # default white
    HIT = "\033[30;103m" if USE_COLOR else ""          # black on yellow bg
    EMPTY = "\033[3;38;5;243m" if USE_COLOR else ""    # italic dim

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

CONF_KEYS = {
    "ISCA": "isca", "MICRO": "micro", "ASPLOS": "asplos", "HPCA": "hpca",
    "DAC": "dac", "ICCAD": "iccad", "DATE": "date", "ASP-DAC": "aspdac",
}

WORD_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9'\-]*")


def iter_papers(confs: list[str] | None, year_from: int | None,
                year_to: int | None):
    folders = [CONF_KEYS[c] for c in confs] if confs else CONF_KEYS.values()
    for folder in folders:
        d = DATA / folder
        if not d.exists():
            continue
        for f in sorted(d.glob("*.json")):
            year = int(f.stem)
            if year_from is not None and year < year_from:
                continue
            if year_to is not None and year > year_to:
                continue
            try:
                payload = json.loads(f.read_text())
            except Exception:
                continue
            for p in payload.get("papers", []):
                yield payload.get("conference"), year, p


def make_excerpt(text: str, needle: str, width: int = 60) -> str:
    if not text:
        return ""
    lt = text.lower()
    idx = lt.find(needle.lower())
    if idx < 0:
        return text[: 2 * width].strip()
    start = max(0, idx - width)
    end = min(len(text), idx + len(needle) + width)
    snippet = ("..." if start else "") + text[start:end] + ("..." if end < len(text) else "")
    return re.sub(r"\s+", " ", snippet)


def highlight(text: str, needles: list[str]) -> str:
    """Wrap each occurrence of any needle in the HIT color (case-insensitive)."""
    if not text or not needles or not USE_COLOR:
        return text
    # Build a single alternation regex; longest first so multi-word phrases win
    parts = sorted({n for n in needles if n}, key=len, reverse=True)
    if not parts:
        return text
    pattern = re.compile("|".join(re.escape(p) for p in parts), re.IGNORECASE)
    return pattern.sub(lambda m: f"{C.HIT}{m.group(0)}{C.RESET}{C.ABSTRACT}",
                       text)


def wrap_lines(text: str, width: int, indent: str) -> list[str]:
    """Word-wrap `text` to `width` columns, prefixing each line with `indent`.
    ANSI escape sequences don't count toward width."""
    ansi = re.compile(r"\x1b\[[0-9;]*m")

    def visible_len(s: str) -> int:
        return len(ansi.sub("", s))

    out: list[str] = []
    line = ""
    for word in text.split():
        if not line:
            line = word
        elif visible_len(line) + 1 + visible_len(word) <= width:
            line += " " + word
        else:
            out.append(indent + line)
            line = word
    if line:
        out.append(indent + line)
    return out or [indent]


def fuzzy_match(needle: str, text: str, threshold: float) -> tuple[bool, str | None]:
    """Token-level fuzzy: pick the best-matching word/phrase from `text`
    against `needle` using SequenceMatcher; accept if ratio >= threshold."""
    if not text:
        return False, None
    needle_lc = needle.lower()
    # exact substring is always a hit
    if needle_lc in text.lower():
        return True, needle
    best_score = 0.0
    best_token = None
    tokens = WORD_RE.findall(text)
    needle_word_count = max(1, len(needle.split()))
    # slide a window of the same word count
    for i in range(len(tokens) - needle_word_count + 1):
        cand = " ".join(tokens[i:i + needle_word_count])
        score = SequenceMatcher(None, needle_lc, cand.lower()).ratio()
        if score > best_score:
            best_score = score
            best_token = cand
            if score == 1.0:
                break
    if best_score >= threshold:
        return True, best_token
    return False, None


def keyword_matches(keyword: str, paper: dict, field: str,
                    mode: str, threshold: float,
                    regex_obj: re.Pattern | None) -> tuple[bool, str, str]:
    """Return (hit, where, excerpt) — where is "title" or "abstract"."""
    sources: list[tuple[str, str]] = []
    if field in ("title", "both"):
        sources.append(("title", paper.get("title") or ""))
    if field in ("abstract", "both"):
        sources.append(("abstract", paper.get("abstract") or ""))
    for where, text in sources:
        if not text:
            continue
        if mode == "regex" and regex_obj is not None:
            m = regex_obj.search(text)
            if m:
                return True, where, make_excerpt(text, m.group(0))
        elif mode == "fuzzy":
            hit, token = fuzzy_match(keyword, text, threshold)
            if hit and token:
                return True, where, make_excerpt(text, token)
        else:  # substring
            if keyword.lower() in text.lower():
                return True, where, make_excerpt(text, keyword)
    return False, "", ""


def main() -> int:
    ap = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    ap.add_argument("keywords", nargs="*", default=[],
                    help="Positional keywords; each is its own AND-group "
                         "(useful for single-term groups).")
    ap.add_argument("--group", action="append", default=[], metavar="A|B|C",
                    help="A synonym group. Within a group, terms are ORed "
                         "(any one match accepts the group). Multiple --group "
                         "flags are ANDed (paper must satisfy every group). "
                         "Separate synonyms with '|' or ','. Repeatable.")
    ap.add_argument("--field", choices=("title", "abstract", "both"),
                    default="both")
    ap.add_argument("--fuzzy", action="store_true",
                    help="Token-level fuzzy match with SequenceMatcher.")
    ap.add_argument("--threshold", type=float, default=0.80,
                    help="Fuzzy similarity threshold (0..1), default 0.80.")
    ap.add_argument("--regex", action="store_true",
                    help="Treat each keyword as a Python regex (case-insensitive).")
    ap.add_argument("--conf", nargs="*", default=None,
                    choices=list(CONF_KEYS), metavar="CONF",
                    help="Restrict to these conferences.")
    ap.add_argument("--from", dest="year_from", type=int, default=None)
    ap.add_argument("--to", dest="year_to", type=int, default=None)
    ap.add_argument("--limit", type=int, default=0,
                    help="Max results to print (default: 0 = show all).")
    ap.add_argument("--json", action="store_true",
                    help="Emit results as JSON (one object per line).")
    ap.add_argument("--show", choices=("excerpt", "abstract", "none"),
                    default="abstract",
                    help="What context to show per hit (default: abstract).")
    ap.add_argument("--no-color", action="store_true",
                    help="Disable ANSI color output.")
    ap.add_argument("--width", type=int,
                    default=int(os.environ.get("COLUMNS", 0)) or 100,
                    help="Wrap text to this column width (default: $COLUMNS or 100).")
    args = ap.parse_args()
    if args.no_color:
        for k in list(vars(C)):
            if not k.startswith("_") and k.isupper():
                setattr(C, k, "")

    if args.fuzzy and args.regex:
        ap.error("--fuzzy and --regex are mutually exclusive")

    # Build groups: each positional keyword becomes a singleton group; each
    # --group "a|b|c" becomes a synonym group. Across groups = AND, within = OR.
    groups: list[list[str]] = [[k] for k in args.keywords]
    for g in args.group:
        terms = [t.strip() for t in re.split(r"[|,]", g) if t.strip()]
        if terms:
            groups.append(terms)
    if not groups:
        ap.error("provide at least one positional keyword or --group")

    mode = "regex" if args.regex else ("fuzzy" if args.fuzzy else "substring")
    # Pre-compile regexes per term if needed
    group_regexes: list[list[re.Pattern | None]] = [
        [re.compile(t, re.IGNORECASE) if args.regex else None for t in g]
        for g in groups
    ]

    hits = []
    for conf, year, paper in iter_papers(args.conf, args.year_from, args.year_to):
        all_groups_ok = True
        per_kw_excerpt: list[tuple[str, str, str]] = []
        for group, regexes in zip(groups, group_regexes):
            group_hit = False
            for term, rx in zip(group, regexes):
                ok, where, excerpt = keyword_matches(
                    term, paper, args.field, mode, args.threshold, rx)
                if ok:
                    per_kw_excerpt.append((term, where, excerpt))
                    group_hit = True
            if not group_hit:
                all_groups_ok = False
                break
        if not all_groups_ok:
            continue
        # Flat list of all terms that matched (for highlighting + reporting)
        matched_terms = sorted({m[0] for m in per_kw_excerpt}, key=len,
                               reverse=True)
        hits.append({
            "conference": conf,
            "year": year,
            "title": paper.get("title"),
            "authors": [a.get("name") for a in paper.get("authors", [])],
            "doi": paper.get("doi"),
            "ee": paper.get("ee"),
            "dblp_url": paper.get("dblp_url"),
            "cited_by_count": paper.get("cited_by_count"),
            "matches": per_kw_excerpt,
            "matched_terms": matched_terms,
            "groups": groups,
            "abstract": paper.get("abstract"),
        })

    hits.sort(key=lambda h: (-(h["cited_by_count"] or 0), -h["year"]))
    if args.limit > 0:
        shown = hits[: args.limit]
    else:
        shown = hits

    if args.json:
        for h in shown:
            print(json.dumps(h, ensure_ascii=False))
        return 0

    indent_meta = "    "
    indent_body = "    "
    body_width = max(40, args.width - len(indent_body))
    # what to highlight: every term across every group
    flat_terms = [t for g in groups for t in g]
    highlight_terms = sorted(set(flat_terms), key=len, reverse=True)

    total = len(hits)
    width_idx = len(str(len(shown)))
    for i, h in enumerate(shown, 1):
        authors_list = h["authors"] or []
        cites = (f" {C.CITES}[{h['cited_by_count']}c]{C.RESET}"
                 if h["cited_by_count"] else "")

        idx_str = f"{C.NUM}#{i:>{width_idx}}{C.RESET}"
        venue = f"{C.VENUE}{h['conference']} {h['year']}{C.RESET}"
        title_hl = highlight(h["title"] or "", highlight_terms)
        title_str = f"{C.TITLE}{title_hl}{C.RESET}"
        # Header line: #N [Conf Year] [Nc] Title
        header = f"{idx_str}  {venue}{cites}  {title_str}"
        print(header)

        # Authors line — full list, wrapped
        if authors_list:
            authors = ", ".join(authors_list)
            for line in wrap_lines(C.AUTHOR + authors + C.RESET,
                                   body_width, indent_meta):
                print(line)

        # DOI / DBLP line
        parts: list[str] = []
        if h.get("doi"):
            parts.append(f"{C.LABEL}doi{C.RESET} {C.DOI}{h['doi']}{C.RESET}")
        if h.get("dblp_url"):
            parts.append(f"{C.LABEL}dblp{C.RESET} {C.DOI}{h['dblp_url']}{C.RESET}")
        if parts:
            print(indent_meta + "  ".join(parts))

        # Body: abstract / excerpt / none
        if args.show == "abstract":
            abs_text = (h.get("abstract") or "").strip()
            label = f"{C.LABEL}Abstract:{C.RESET}"
            if not abs_text:
                print(f"{indent_meta}{label} {C.EMPTY}<empty>{C.RESET}")
            else:
                hl = highlight(abs_text, highlight_terms)
                print(f"{indent_meta}{label}")
                for line in wrap_lines(C.ABSTRACT + hl + C.RESET,
                                       body_width, indent_body):
                    print(line)
        elif args.show == "excerpt":
            shown_wheres: set[str] = set()
            for kw, where, excerpt in h["matches"]:
                if where in shown_wheres:
                    continue
                shown_wheres.add(where)
                if where == "title":
                    # The title is already shown above (highlighted) — no need
                    # to repeat it as an excerpt.
                    continue
                snippet = highlight(excerpt, highlight_terms)
                label = f"{C.LABEL}{where}:{C.RESET}"
                print(f"{indent_meta}{label}")
                for line in wrap_lines(C.ABSTRACT + snippet + C.RESET,
                                       body_width, indent_body):
                    print(line)
        print()

    tail = f"{C.DIM}{total} matches"
    if len(shown) < total:
        tail += f" (showing {len(shown)})"
    tail += C.RESET
    print(tail)
    return 0


if __name__ == "__main__":
    sys.exit(main())
