---
name: index-classify
description: "Classify the years of any monthly climate index (SIOD, ENSO/RONI, IOD/DMI, or another time series) as positive, negative or neutral and grade them weak to very strong, from the index in a chosen peak season (e.g. DJF), from runs of months beyond a threshold, or from reference terciles. Prints a table, the matching years, or JSON. Use to pick SIOD or IOD event years for composites and analogs, or to apply an ENSO-style event rule to another index."
license: MIT
compatibility: Requires Python 3.12 and uv. Works on Zarrs from other skills; no network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/classify_index.py *)
metadata:
  catalog-group: agent-tooling
---

# index-classify

Gives every index year a phase and strength.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/classify_index.py -i INDEX.zarr [-v VAR] [--season DJF] [--year-start-month 7] [--by season|event|tercile] [--season-value mean|middle] [--standardize none|all|month|season] [--reference 1991-2020] [--smooth N] [--threshold 0.5] [--strengths 1.0,1.5,2.0] [--min-months 3] [--names positive,negative] [--phase NAME] [--min-strength weak] [--years YYYY-YYYY] [--include-provisional] [--emit table|years|json]
```

### Arguments
- `--input`, `-i` — Zarr with a monthly index on `time`.
- `--variable`, `-v` — index variable. Default: the only time series.
- `--season` — peak season, month initials (`DJF`, `SON`, `NDJFMA`) or numbers (`12,1,2`). Default: `DJF`.
- `--year-start-month` — first month of an index year, labelled by the year it starts: `7` gives July–June (`1997/98`), `1` calendar years. The season must not cross it. Default: 7.
- `--by` — `season`: the season value beyond ±threshold, strength from its size. `event`: a run of at least `--min-months` months beyond ±threshold covering the season's middle month, strength from the run's peak. `tercile`: above or below the reference terciles, no strength. Default: `season`.
- `--season-value` — `mean` of the season's months, or the `middle` month (for 3-month running indices like RONI). Default: `mean`.
- `--standardize` — divide by a reference SD first: `none`, `all` months, each calendar `month`, or the `season` values (not with `event`). Default: `none`.
- `--reference` — years for SDs and terciles. Default: `1991-2020`.
- `--smooth` — centred running mean over N months first. Default: 1.
- `--threshold` — phase threshold (index units, or SD when standardized). Default: 0.5.
- `--strengths` — floors of moderate, strong, very_strong; fewer gives fewer classes. Default: `1.0,1.5,2.0`.
- `--min-months` — with `event`: months in a row. Default: 3.
- `--names` — names of the positive and negative phase. Default: `positive,negative`.
- `--phase` — keep only this phase (a name, `positive`, `negative` or `neutral`).
- `--min-strength` — with `--phase`: weakest kept. Default: `weak`.
- `--years` — keep years `YYYY` or `YYYY-YYYY`.
- `--include-provisional` — also keep years whose season is incomplete or whose run is still going.
- `--emit` — `table`, `years` (space-separated, for `analog-composite --years`) or `json`. Default: `table`.

### Output
Rows of year label, phase, strength, season `value` (standardized when asked), run `peak` and span (with `event`), provisional flag. stderr: the series span and rule.

### Notes
- Recipes:
  - SIOD (`siod-index`): `-v siod --standardize season` (DJF in DJF SD units). RAMP Lab's sustained events: `-v siod --by event --smooth 3 --standardize all --threshold 1 --min-months 3 --strengths 1.5,2.0`.
  - ENSO (`iod-enso-fetch --index roni`): `--by event --season-value middle --min-months 5 --names el_nino,la_nina` gives exactly `enso-classify`.
  - IOD (monthly DMI): `--season SON --year-start-month 1 --standardize season`.
- Years are labelled by the year they start: SIOD `2019` is DJF 2019/20. Fetch composites with that offset.
- Check overlap with ENSO before attributing rainfall to another index.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/classify_index.py -i siod.zarr -v siod --standardize season --phase negative --min-strength moderate --emit years
```
Prints the moderate-to-strong negative SIOD summers since 1981 (1982 1997 2001 2002 2019 2023).
