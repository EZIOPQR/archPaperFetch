# paper-survey skill

A Claude Code skill that turns a research topic into a categorized Markdown survey of papers in a local **paperFetch**-format dataset (DBLP+OpenAlex metadata for ISCA / MICRO / ASPLOS / HPCA / DAC / ICCAD / DATE / ASP-DAC).

## What's in this skill

```
paper-survey/
├── SKILL.md                  # workflow Claude follows
├── README.md                 # this file
└── scripts/
    ├── search.py             # keyword-group search (CLI, standard library only)
    └── render_survey.py      # deterministic Markdown renderer
```

## Install

Drop the folder into a Claude Code skills directory:

```sh
# project-local
cp -r paper-survey  <your-project>/.claude/skills/

# or globally
cp -r paper-survey  ~/.claude/skills/
```

## Point it at a dataset

You need a directory of `{conf_key}/{year}.json` files. Each JSON has a top-level `papers` array; every paper has `title`, `authors`, `abstract`, `doi`, `conference`, `year`. (The dataset produced by [paperFetch](../../README.md) works out of the box.)

The search script picks a data directory in this order:

1. `--data-dir <path>` on the command line
2. `$PAPERFETCH_DATA` environment variable
3. A `data/` folder next to the skill folder
4. (Legacy) a `data/` two or three levels above the script

```sh
export PAPERFETCH_DATA=/path/to/paperFetch/data
```

## Use it from Claude Code

Just describe a research topic:

> "找一下所有 RRAM 部署大模型的工作"
> "近三年 chiplet floorplanning 综述"
> "neuromorphic accelerator papers in ISCA/MICRO 2020+"

Claude will:

1. Propose 1–3 keyword **synonym groups** (e.g. `rram | reram | memristor` ∧ `llm | language | nlp`) and ask you to confirm.
2. Run `scripts/search.py --group "…" --group "…"` — within-group OR, across-group AND.
3. Spawn parallel subagents to read every hit's title + abstract and classify them.
4. Build a `decisions.json` (per-paper relevance + category) and pass it to `scripts/render_survey.py`, which writes the final Markdown.

## Use the scripts directly (no Claude)

`search.py` is a standalone CLI:

```sh
python3 scripts/search.py --group "rram|reram|memristor" --group "llm|language|nlp" \
  --conf ISCA MICRO HPCA --from 2022
```

Useful flags: `--field title|abstract|both`, `--conf …`, `--from / --to`, `--limit N`, `--json`, `--show abstract|excerpt|none`. Add `--fuzzy` for typo-tolerant matching or `--regex` for regex queries. Pretty-printed output is colorized in a terminal; piped output is plain.

`render_survey.py` takes one `hits.jsonl` (from `search.py --json`) plus a `decisions.json` mapping `{i, relevant, category}` to produce the final categorized Markdown report:

```sh
python3 scripts/render_survey.py \
  --hits /tmp/hits.jsonl \
  --decisions /tmp/decisions.json \
  --out survey.md
```

See `SKILL.md` for the full agent workflow and the exact `decisions.json` schema.
