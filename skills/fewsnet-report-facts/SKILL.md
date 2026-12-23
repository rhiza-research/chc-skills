---
name: fewsnet-report-facts
description: "Assemble the facts pack for a FEWS NET-style seasonal monitor: merge the plan (report dates, seasons, figures, analyst notes, gaps), the region-facts JSON blocks (per-country, admin-1 and zone statistics of each map) and the ENSO and IOD statements into one facts.json, the only source of numbers the report writer may use. Use after running the calls of a fewsnet-report-plan plan and before writing."
license: MIT
compatibility: Requires Python 3.12 and uv. No network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/assemble.py *)
metadata:
  catalog-group: agent-tooling
---

# fewsnet-report-facts

Reads the plan and its outputs and writes the facts pack as JSON.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/assemble.py --plan REPORT/plan.json [--part a.json --part b.json ...] [--context enso=enso.zarr] [--min-share 0.2] -o REPORT/facts.json
uv run ${CLAUDE_SKILL_DIR}/scripts/assemble.py --show REPORT/facts.json [--block season_poa ...]
```

### Arguments
- `--plan` — `plan.json` from `fewsnet-report-plan`. Required unless `--show`.
- `--part` — a `region-facts` JSON, repeatable. Default: the plan's `facts_parts`, relative to the plan's folder.
- `--context` — `KEY=PATH`, repeatable: `enso=` a Zarr from `iod-enso-fetch --index cpc-enso-outlook`, `iod=` one from `--index iod`. Default: the plan's `context`.
- `--min-share` — admin-1 units with less data coverage than this (`valid_share`, 0–1) are left out of `admin_1_means`. Default: 0.2.
- `--show` — print an existing `facts.json` and exit, with no `-o`: the overview (report, seasons, figures, notes, gaps, context, and one line per fact block), or with `--block` the blocks in full.
- `--block` — with `--show`, a fact block to print (repeatable), or `all`. Default: the overview.
- `-o`, `--output` — the facts pack, `.json`. Required unless `--show`.

### Output
Prints the overview of the pack, and writes `facts.json`: `report`, `seasons`, `figures`, `analyst_notes`, `gaps`, `notes_for_writer` (the rounding and coverage rules first), `context` (ENSO synopsis, alert status and outlook probabilities; IOD latest weeks), and `observations_and_forecasts`: one block per fact with its description, units, source, per-country mean / median / area shares / valid_share, the lowest and highest admin-1 units, admin-1 means and named zones.

### Notes
- Read the pack through `--show` (the overview, then each block with `--block NAME`) rather than opening the file: the pack is about 100 KB, and a file reader that shows only parts of a file (as on weather chat) misses most of it.
- A missing fact JSON stops the assembly with the list of missing files. Run their steps, or pass the ones that exist with `--part` and drop the figures that need the others from the plan.
- A warning lists figures whose fact blocks are not in the pack.
- The writer may use only numbers in this file, as written or rounded to a whole number; `fewsnet-report-check` holds the draft to that.
