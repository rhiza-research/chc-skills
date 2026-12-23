---
name: fewsnet-report-plan
description: "Plan a FEWS NET-style agroclimatic seasonal monitor for a region and issue date: work out which seasons are in progress and the periods to show (season to date, last pentad and month, last dekad), and write plan.json with every figure (what it shows, its source line) and every fact block, each with the exact skill calls that make it, plus the ENSO context step, the gaps to state and the notes for the writer. Regions: southern Africa, East Africa, West Africa. Use as the first step of making such a report."
license: MIT
compatibility: Requires Python 3.12 and uv. No network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/plan.py *)
metadata:
  catalog-group: agent-tooling
---

# fewsnet-report-plan

Expands the region's bundled recipe for one issue date into a plan of skill calls. It runs nothing itself.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/plan.py --region southern_africa [--date YYYY-MM-DD] [--data-through YYYY-MM-DD] [--analyst-notes notes.md] -o REPORT/plan.json
uv run ${CLAUDE_SKILL_DIR}/scripts/plan.py --show REPORT/plan.json [--steps 10-20]
uv run ${CLAUDE_SKILL_DIR}/scripts/plan.py --list-regions
```

### Arguments
- `--region` — the recipe: `southern_africa`, `east_africa`, `west_africa`. Required unless `--show` or `--list-regions`.
- `--date` — the issue date. Default: today.
- `--data-through` — last day of observed data. Default: the end of the last complete pentad two days before the issue date.
- `--analyst-notes` — a text or markdown file of field reports and official statements (the regional climate outlook, reservoir levels), one per paragraph. They go into `analyst_notes`, and the "no field reports" gap is dropped.
- `--list-regions` — print the recipe names and exit.
- `--show` — print the numbered run steps of an existing `plan.json` and exit, with no `-o`.
- `--steps` — with `--show`, a range of steps such as `10-20` (or one step, `12`). Default: all.
- `-o`, `--output` — the plan, `.json`. Required unless `--show` or `--list-regions`.

### Output
Prints every run step, numbered (`STEP 12 [fact wrsi_anomaly] fews-net-fetch …`, with any note under it; each figure's `FIGURE n: what it shows` line and its note come before its first step), and writes `plan.json` with:
- `report` (region, dates, countries, profile), `seasons.in_progress`, `analyst_notes`, `notes_for_writer`, `gaps`.
- `figures`: number, file (`figures/figN.png`), `shows`, `source_line`, the fact blocks it carries, and a `note` for the writer where needed.
- `run`: the skill calls in order, each `{for, skill, args}`, some with a `note`. Paths are relative to the plan's folder (`figures/`, `facts/`, `work/`).
- `facts_parts` and `context`: the files `fewsnet-report-facts` reads.

Recipes with named areas (East Africa: Karamoja, Liben, …) also write `zones.json` beside the plan, for `region-facts --groups`.

### Notes
- Work from the printed steps (or `--show`), not by opening `plan.json`: a file reader that shows only parts of a file (as on weather chat) misses steps.
- Run the `run` calls in order from the plan's folder. A call that fails because a product is not yet out (a monthly layer not yet on the data portal; a forecast not yet issued) is rerun for the period before; update that figure's `shows` line and the fact's `--describe` to match.
- Rainfall facts read `chirps-latest` layers from `fews-net-fetch`: final CHIRPS where it exists and preliminary CHIRPS for the weeks after it, so a window across a month end is complete. When the data are under 40 days old the descriptions say the latest weeks are preliminary.
- Figures follow the season: onset maps early in the season, WRSI once crops are in, the seasonal outlook while the next season is ahead.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/plan.py --region southern_africa --date 2027-03-04 -o djf_2027/plan.json
```
Plans the March 2027 issue: rainfall 1 Oct 2026-28 Feb 2027 and December-February, February rainfall, WRSI and NDVI to 28 February, January soil moisture (the data portal lags about six weeks), land surface temperature, the CHIRPS-GEFS, SubC and NMME forecasts, and ENSO.

## Details

### Recipes
`data/regions/<region>.yaml` holds `countries`, `vars` (bbox, base URLs), `seasons` (`id`, `name`, `months`, `start_month`), `seasons_ended`, `figures` (each with `shows`, `source_line`, `note`, `steps` and `facts`, each fact with its own `steps`), `context`, `zones`, `notes_for_writer` and `gaps`. A figure, step, fact or note with `months` applies only when `data_through` falls in those months; with `season` only while that season runs; with `when: forecast_is_current` (or `not forecast_is_current`) only for an issue made within 3 days of its date.

Template variables in `shows`, `note` and `args`:
- Dates: `issue_date`, `issue_label`, `issue_month` (YYYY-MM), `data_through`.
- Pentads: `pentad` (1-72), `pentad2` (two digits, CHC file names), `pentad_start`, `pentad_label`; the last 2 and 6 pentads `p2_start`, `p2_label`, `p6_start`, `p6_label`.
- The last complete dekad and month: `dekad_start`, `dekad_end`, `dekad_label`, `month_start`, `month_end`, `month_label`, and the month before it `prev_month_start`, `prev_month_end`, `prev_month_label`; `month_fallback`, what to do when a monthly product is not out for `month_*` yet (rerun for the month before while it ended within 45 days of the issue date, else leave the figure out).
- `chirps_layer` (`chirps-latest`: final CHIRPS, then the preliminary pentads after it) and `chirps_note`; `forecast_is_current`; `n` and `out` (the figure's number and file).
- Per season in progress, `{<id>.start}`, `{<id>.label}`, `{<id>.pentads}`, `{<id>.pentads2}`, `{<id>.year}`; in a season's `name`, `{y1}` and `{y2}` (its start and end years).
- Anything under `vars`. An unknown variable stops the plan with an error.
