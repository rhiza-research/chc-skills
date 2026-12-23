---
name: fewsnet-report-check
description: "Check a draft FEWS NET-style report (markdown) against its facts pack: list every number in the text that is not in the pack (allowing whole-number rounding, years, dates and figure numbers), check that figures are embedded and first cited in order, flag field observations written without analyst notes, and compare length, Key Messages and the count of values with units against the region's measured report shape. Use after drafting and before handing the report over."
license: MIT
compatibility: Requires Python 3.12 and uv. No network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/check.py *)
metadata:
  catalog-group: agent-tooling
---

# fewsnet-report-check

Prints a JSON verdict on one draft.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/check.py --draft REPORT/report.md --facts REPORT/facts.json [--region southern_africa] [--strict]
```

### Arguments
- `--draft` — the draft report, with figures as `![Figure N. title](file)` and `Source:` lines: markdown (`.md`), or an HTML page that holds it (`.html`, either the markdown inside `<pre>` or rendered headings, paragraphs and `<img>` figures). For HTML only the page text is checked: styling, scripts and the stored processing history are ignored.
- `--facts` — `facts.json` from `fewsnet-report-facts`.
- `--region` — the report shape to check: `southern_africa` or `east_africa`. Default: the pack's `report.profile`; other regions get no length or number checks.
- `--strict` — exit with an error while any warning remains.

### Output
JSON on stdout: `words`, `words_with_captions`, `data_values` (values with a unit; a range counts once), `sentences`, `sentence_len_median`, `key_messages_paragraphs`, `headings`, `figures_embedded`, `figure_refs_first_mentions`, `untraceable_numbers` (each with the text around it), `warnings`, `passed`.

### Notes
- Fix every `untraceable_numbers` entry that is a number of yours; a few are false alarms (a number inside a place or product name). Then rerun.
- Shapes: East Africa 1,300–1,600 words with captions, 4–5 Key Messages paragraphs, up to 6 values; southern Africa 1,550–3,450 words, 4–7 paragraphs, up to 16 values.
- The field-observation check looks for a few phrases only (livestock deaths, planting progress, prices, reservoir levels); it does not replace reading the draft.
