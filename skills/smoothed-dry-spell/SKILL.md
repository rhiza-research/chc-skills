---
name: smoothed-dry-spell
description: "Count dry-spell days in each rainy season of a daily rainfall Zarr using a smoothed definition: a day is dry when the mean rain over it and the next 9 days is below 1 mm/day, counted from the CHC onset to the season end, in spells of 10 days or more. Writes total dry-spell days, spell count, longest spell and onset day per season and cell. Use for seasonal drought monitoring, ENSO impact composites and in-season tracking where one shower should not end a dry spell."
license: MIT
compatibility: Requires Python 3.12 and uv. Works on Zarrs from other skills; no network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/dry_spell.py *)
metadata:
  catalog-group: transforms
---

# smoothed-dry-spell

Writes one value per season (labelled by its start date) of smoothed dry-spell statistics after onset.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/dry_spell.py -i DAILY.zarr -o OUT.zarr --season-start MM-DD --season-end MM-DD [-v precip] [--onset chc|season-start] [--window 10] [--threshold 1] [--min-length 10]
```

### Arguments
- `--input`, `-i` — daily rainfall Zarr on `time` (rates such as `mm day-1` or daily totals in `mm`), any other dims. Missing days are allowed.
- `--variable`, `-v` — rainfall variable. Default: `precip`.
- `--season-start`, `--season-end` — first and last day of the season, `MM-DD`; a season may cross New Year (`10-01` to `04-30`). Every season whose start is in the data is computed.
- `--onset` — `chc`: count from the first day whose next 10 days total ≥ 25 mm and whose following 20 days total ≥ 20 mm; `season-start`: count from the season start. Default: `chc`.
- `--window` — forward smoothing window in days. Default: 10.
- `--threshold` — a day is dry when its window's mean is below this, mm/day. Default: 1.
- `--min-length` — shortest dry spell counted, in days. Default: 10.
- `--output`, `-o` — output Zarr.

### Output
- Dims `(time, …)` with `time` = season start and CF `time_bounds` to the day after the season end.
- `dry_spell_days` (day): days in spells of at least `--min-length`. `dry_spell_count`: those spells. `longest_dry_spell` (day): longest run of dry days, any length. `onset_day` (day): days from season start to onset.
- `evaluated_days`: days from onset with a full window of data.
- All but `evaluated_days` are NaN where no onset was found (a failed season) or the season has no data.
- Attrs `dry_spell_definition`, `season`, and `partial_seasons` listing seasons that run past the data, counted so far.

### Notes
- A day whose window holds a missing day or runs past the data is not dry. The last `window − 1` days of a season use rain after it, so fetch about 10 days past the season end.
- The forward window ends a spell about 9 days before rain returns and starts it on the first day the window clears. Spell lengths are not comparable with classic consecutive-dry-days counts.
- An onset on the last days of the season needs 30 days of data after it, so late-season onsets near the data end are not found.
- For ENSO composites, pass the output to `analog-composite`: seasons are labelled by their start year, the same year `enso-classify` gives an event, so no `--year-offset` is needed.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/dry_spell.py -i chirps_sadc_daily.zarr -o sadc_dry_spells.zarr --season-start 10-01 --season-end 03-31
```
Writes, for every October–March season in the CHIRPS record over southern Africa, the days in 10-day-or-longer smoothed dry spells after onset.

## Details

Follows Magadzire et al. (2026), who found this smoothed count carries ENSO skill that the classic consecutive-dry-days count misses. The onset is the CHC start-of-growing-season rule (25 mm in 10 days, then 20 mm in the next 20 days).
