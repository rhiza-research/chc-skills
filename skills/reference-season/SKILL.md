---
name: reference-season
description: "Move the dates of a weather-skills Zarr by whole calendar years onto one shared reference season (e.g. Aug 1999 – Jul 2000), so several years — analog years, a climatology, the observed current year, forecast valid dates — plot on one date axis without wrapping at New Year or shifting in leap years. Several Zarrs can be shifted in one run. Use before overlaying seasons from different years on one time axis."
license: MIT
compatibility: Requires Python 3.12 and uv.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/reference_season.py *)
metadata:
  catalog-group: transforms
---

# reference-season

Relabels the time axis only: each date moves by a whole number of years into the reference season, keeping its month, day and time of day. Values are unchanged.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/reference_season.py -i IN.zarr -o OUT.zarr --season-start MM-DD \
  [--reference-year YYYY] [--stack] [--time-dim time] [--feb29 error|drop|feb28]

# several Zarrs in one run: one -o per -i, paired in order
uv run ${CLAUDE_SKILL_DIR}/scripts/reference_season.py --season-start MM-DD   -i A.zarr -o A_ref.zarr -i B.zarr -o B_ref.zarr [...]
```

### Arguments
- `--input`, `-i` — Zarr with a time axis of dates: gridded, station or area mean. Repeatable.
- `--output`, `-o` — output Zarr, replaced if it exists. Give one per `--input`: the first `-o` is written from the first `-i`, and so on. A count mismatch, two equal outputs, or an output that is also an input exits 2.
- `--season-start` — first day of each season, `MM-DD`. A date on or after it belongs to that year's season: with `08-01`, 5 Jan 2027 is in season 2026. `02-29` exits 2.
- `--reference-year` — year the reference season starts in. Default `1999` for a start in March–December (the season runs into February 2000) and `2000` for January–February, so the reference season always holds 29 Feb.
- `--stack` — allow an input spanning several seasons. Without it, more than one season in an input exits 2 and lists the season years found. It applies to each input on its own; it never merges inputs.
- `--time-dim` — the axis to remap. Default: `time`.
- `--feb29` — 29 Feb source dates when the reference February has 28 days (only possible with an explicit non-leap `--reference-year`): `error` (default; exit 2 listing them), `drop`, or `feb28` (map to 28 Feb).

### Output
- `time` — dates in the reference season, attrs `standard_name: time`, `axis: T`, `reference_season: "true"`.
- `source_time` — the original dates, along `time` (`(season_year, time)` with `--stack`).
- `season_year` — integer year each season began: a coord along `time` (all equal) without `--stack`, a leading dim with it.
- `time_bounds` — when the input has bounds: the cell start is moved and the cell length kept exactly, so the week 25 Feb – 4 Mar 2023 becomes 25 Feb – 3 Mar 2000 (still 7 days). The label keeps its place inside the cell. With `--stack`, if seasons give the same mapped start different ends (monthly cells across February), bounds stay per `season_year`.
- Dataset attrs `reference_season_start` (`MM-DD`), `reference_year`, `reference_season_end` (exclusive, one year after the start).
- Data variables, units, `aggregation_period`, `data_interval`, `cell_methods`, `aggregation_coverage`, members and spatial or station dims pass through.
- With `--stack`, seasons are outer-joined on one sorted time axis; a day one season lacks is NaN, never filled.
- stdout: one line per season, `<season_year>: <first source date> -> <first mapped date>`, e.g. `2026: 2026-08-01 -> 1999-08-01`. With several inputs each line starts with the input path: `area_2026.zarr: 2026: 2026-08-01 -> 1999-08-01`.
- With several inputs, each output's data and attrs come from its own input only. Its `weather_skills_history` entry is the run's: it lists every input of the run.

### Notes
- Forecasts must be on valid dates: a `step` dim with more than one lead, or a `time` holding inits (`forecast_reference_time`), exits 2 — run `step-to-time` first.
- Non-standard calendars (`noleap`, `360_day`, `all_leap`, `julian`) exit 2 — run `convert-calendar` first. Standard-calendar cftime dates are accepted and written as datetime64.
- Cells longer than 366 days (bounds, `aggregation_period` or `data_interval`) exit 2.
- Mapped labels within one season must be unique and increasing; an unsorted input, duplicate dates, or `--feb29 feb28` landing on an existing 28 Feb exits 2.
- An empty time axis exits 1.
- With several inputs, every input is checked and mapped before anything is written: one refused input (its path leads the error) writes no outputs.
- To mark a date such as a forecast init on the plot, map it with the same rule: with `--season-start 08-01`, 1 Dec 2026 → `1999-12-01`.

### Example
```bash
pairs=(); for y in 1982 1997 2015 2026; do pairs+=(-i chirps_area_$y.zarr -o ref_area_$y.zarr); done
uv run ${CLAUDE_SKILL_DIR}/scripts/reference_season.py --season-start 08-01 "${pairs[@]}"   -i cumulus_fc_valid.zarr -o ref_cumulus_fc.zarr
```
Puts the Aug–Jul seasons of three analog years, the current season and a forecast (after `step-to-time`) on the 1 Aug 1999 – 31 Jul 2000 axis, ready for one `plot` with `x: '@Y1982.time'` and a date x-axis (`tickformat: "%-d %b"`).

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/reference_season.py -i chirps_area_1991_2020.zarr --season-start 10-01 --stack -o ref_ond_stack.zarr
```
Stacks every October–September season in the input into `(season_year, time)` on one reference axis.
