---
name: paper-survey
description: Survey a local paperFetch dataset (DBLP+OpenAlex JSON for ISCA / MICRO / ASPLOS / HPCA / DAC / ICCAD / DATE / ASP-DAC) on a research topic and write a categorized Markdown report. Use whenever the user gives a research topic, theme, or question (e.g. "RRAM 部署大模型", "neuromorphic processors", "find all chiplet floorplanning papers", "近三年 LLM 加速器") and wants a curated, classified summary of papers. Designs synonym keyword groups, confirms them with AskUserQuestion, runs search.py, fans classification out to parallel subagents, then hands off to render_survey.py to deterministically write the Markdown — the main agent never retypes titles or abstracts.
---

# paper-survey

Given a research topic, produce a classified Markdown survey of every relevant paper in a local paperFetch JSON dataset. Two bundled scripts under `scripts/` do all the deterministic work; the agent's job is keyword design, relevance filtering, and category naming.

## Prerequisites

- Python 3.10+. No third-party libraries — only the standard library.
- A paperFetch-format dataset on disk: a directory holding `{conf_key}/{year}.json` files where each JSON has a `papers` array with `title`, `authors`, `abstract`, `doi`, etc. Conferences supported: ISCA, MICRO, ASPLOS, HPCA, DAC, ICCAD, DATE, ASP-DAC (folder names `isca`, `micro`, `asplos`, `hpca`, `dac`, `iccad`, `date`, `aspdac`).
- Point the search script at that dataset, in order of precedence:
  1. `--data-dir <path>` flag on every `search.py` call, or
  2. `export PAPERFETCH_DATA=<path>` once per session, or
  3. Place a `data/` directory next to the skill folder.

## Workflow

### Step 1 — Decompose the topic into 1–3 aspect groups

Treat the topic as the **intersection** of 1–3 conceptual aspects. Each aspect becomes a synonym group; within a group terms are ORed, across groups they are ANDed.

| Topic | Groups |
|---|---|
| "RRAM 部署大模型" | `{rram, reram, memristor}` ∧ `{llm, language, nlp}` |
| "chiplet floorplanning" | `{chiplet}` ∧ `{floorplan}` |
| "neuromorphic processors" | `{neuromorphic, spiking, snn}` |
| "fine-grained heterogeneous DNN accelerator" | `{hetero}` ∧ `{dnn, neural, cnn, transformer}` ∧ `{accelerator, accel, npu}` |

For each aspect, draft 2–4 candidate substrings that maximize recall in conference-paper text:

- **Prefer short stems** that uniquely identify the concept. `hetero` covers heterogeneous/heterogeneity; `quant` covers quantize/quantized/quantization; `language` already nails LLM/NLP without "large language model".
- Use lower-case substrings; the matcher is case-insensitive.
- Avoid generic stems like `mem`, `arch`, `gpu` that would match almost every paper in this corpus.

### Step 2 — Confirm groups with the user

Call `AskUserQuestion` **once per aspect group**. Each candidate term is one option, with a one-sentence description on what it catches / risks. Use `multiSelect: true` so the user can drop bad candidates and add their own. Phrase: "针对 <aspect 名称>，使用哪些关键词？（可多选）"

Even single-aspect topics get one confirmation question for the synonym list.

### Step 3 — Run the search

```sh
python3 <skill-dir>/scripts/search.py \
  --group "rram|reram|memristor" \
  --group "llm|language|nlp" \
  --json > /tmp/paper-survey-hits.jsonl
```

`--group "a|b|c"` is one synonym group; pipes or commas separate terms within. Multiple `--group` flags are ANDed. Add `--conf ISCA MICRO --from 2022 --to 2026` if the user implied a scope. The JSON output is one paper per line, with `title`, `abstract`, `authors`, `doi`, `conference`, `year`, and a `matched_terms` list.

After running, count hits (`wc -l`):
- **0** → ask the user to drop or broaden the most restrictive group, then retry.
- **> 400** → warn the user; suggest a year filter or an extra group before classifying.

### Step 4 — Fan classification out to parallel subagents

The hits contain false positives (keyword collisions that aren't really about the topic). Subagents read title + abstract and (a) judge relevance, (b) propose a fine-grained category.

Pick subagent count from paper count:

| Papers | Subagents |
|---|---|
| ≤ 30 | 0 (do it inline) |
| 31–120 | 3 |
| 121–240 | 5 |
| > 240 | 8 |

Split `/tmp/paper-survey-hits.jsonl` into contiguous line-range slices and launch all subagents **in a single message** with parallel `Agent` calls (`subagent_type: general-purpose`). Each subagent prompt must include:

1. The verbatim user topic.
2. The confirmed synonym groups, so the subagent understands what intersection produced the hits.
3. Its slice — either the JSON inline or a path + line range.
4. Output format: one JSONL line per paper, `{"i": <orig 0-based line index>, "relevant": bool, "category": "<short label>", "why": "<one sentence>"}`. The category names the paper's specific angle on the topic (e.g. "RRAM inference accelerator", "RRAM training with novel mapping", "non-volatile-memory survey"). Mark `relevant: false` only when the abstract makes clear the paper is not really about the topic. When in doubt, keep it (`relevant: true`, category `"unclear"`).
5. **No prose, no markdown, no recommendation list, no rewriting of titles or abstracts.** The main agent owns the final report.

Wait for every subagent to return, then aggregate.

### Step 5 — Normalize categories

Cluster the per-paper labels into 2–6 final categories that read naturally for the user's topic. Match the user's language (Chinese topic → Chinese category names). Anything that is `relevant: true` but doesn't fit a major cluster goes in `其他 / Other`. **Never drop a relevant paper.** `relevant: false` papers get listed in a final small "已剔除（疑似不相关）" section for audit.

### Step 6 — Write a decisions.json and let the renderer build the Markdown

The main agent does NOT retype titles or abstracts — slow and risks hallucination. Instead emit a small JSON of decisions and let `scripts/render_survey.py` deterministically assemble the report. The renderer reads the original `hits.jsonl` byte-for-byte and only adds `**…**` around keyword occurrences.

`/tmp/paper-survey-decisions.json`:

```json
{
  "topic": "<verbatim user topic>",
  "groups": [["rram","reram","memristor"], ["llm","language","nlp"]],
  "category_order": ["RRAM-based LLM inference accelerator",
                     "RRAM-based LLM training",
                     "PIM survey / position"],
  "conf_filter": ["ISCA","MICRO","HPCA","ASPLOS"],
  "year_from": 2022,
  "decisions": [
    {"i": 0, "relevant": true,  "category": "RRAM-based LLM inference accelerator"},
    {"i": 1, "relevant": false, "category": null},
    {"i": 2, "relevant": true,  "category": "PIM survey / position"},
    {"i": 3, "relevant": true,  "category": "Unrecognized angle"}
  ]
}
```

Rules:
- `i` is the zero-based line index in `hits.jsonl`. Cover **every** paper.
- If `relevant=true` but the paper's `category` isn't in `category_order`, it goes to "其他".
- If `relevant=false`, it goes to "已剔除（疑似不相关）".
- `category_order` is the section order; keep it 2–6 entries.

Then run:

```sh
python3 <skill-dir>/scripts/render_survey.py \
  --hits /tmp/paper-survey-hits.jsonl \
  --decisions /tmp/paper-survey-decisions.json \
  --out output/survey-<slug>.md
```

The renderer:
- Wraps every case-insensitive occurrence of any group term in `**…**` (titles and abstracts).
- Numbers footnotes globally in body order; one footnote per paper holding the full title, authors, DOI link, citation count, and abstract.
- Falls back to `> *（摘要缺失）*` when the abstract is null.
- Prints a JSON stats summary to stdout.

After it finishes, print the absolute path of the report and the stats line. **Do not paste the whole report into chat.**

## Operating notes

- Always use `--json` when feeding results to subagents; the colorized output is for direct user display only.
- Do not use `--fuzzy` in this skill — it injects too much noise for academic searches. Substring is correct.
- Multi-aspect AND drops coverage fast. Two strong groups beat three marginal ones.
- The whole pipeline is idempotent: re-running with the same topic overwrites the report file.
- Replace `<skill-dir>` with the absolute path to this skill folder (provided when the skill loads).
