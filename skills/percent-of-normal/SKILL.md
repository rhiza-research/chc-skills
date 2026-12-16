---
name: percent-of-normal
description: "Express a weather-skills Zarr as a percent of its normal, field / normal × 100, cell by cell: forecast or observed rainfall as percent of the climatological mean for the same window. Converts the normal to the field's units, broadcasts a climatology over time or members, and can mask dry cells where the normal is too small. Use for percent-of-normal (percent-of-average) rainfall maps and tables."
license: MIT
compatibility: Requires Python 3.12 and uv.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/percent_of_normal.py *)
metadata:
  catalog-group: transforms
---

# percent-of-normal

Writes `100 × field / normal` in `%` for each data variable the two inputs share.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/percent_of_normal.py -i FIELD.zarr -i NORMAL.zarr -o OUT.zarr [--min-normal QUANTITY] [-v VAR ...]
```

### Arguments
- `--input`, `-i` — pass exactly twice: first the field (a forecast or observations), then its normal (a climatology mean for the same window and quantity).
- `--output`, `-o` — output Zarr, replaced if it exists. Do not point it at an input.
- `--min-normal` — write NaN where the normal is below this (`1 mm` for a week, `0.5 mm day-1`). A bare number is in the field's units. Use it for dry regions and dry seasons, where a normal of a few tenths of a mm turns 2 mm of rain into 1000 %.
- `--variable`, `-v` — only these variables; each must be in both inputs. Repeatable. Default: every data variable the inputs share.

### Output
- One variable per name, in `%`, on the aligned dims. Variables not selected are dropped; dataset attrs come from the field.
- `long_name` gains ` percent of normal` (`Total precipitation percent of normal`). `standard_name`, `GRIB_name`, `short_name` and `cell_methods` are dropped: the result is no longer rainfall in mm. `aggregation_period` is kept, so the window stays on record.
- A normal of 0 or less is written as NaN, as is any cell under `--min-normal`.

### Notes
- The normal is converted to the field's units first (`m` against `mm` works). A rate against a total (`mm day-1` vs `mm`) exits 2: run `convert-to-totals` or `accumulate` on one of them so both are the same kind.
- Precipitation totals over different `aggregation_period`s (a 7-day total against a daily normal) exit 2. Total both over the same window first (`accumulate`, `aggregate-temporal`).
- Absolute temperatures exit 2: 0 °C is not "no temperature". Use `difference` for a temperature anomaly.
- A dim on only one side broadcasts: a `(latitude, longitude)` normal against a `(time, number, latitude, longitude)` forecast gives one percent per time and member. If each side has a dim the other lacks (`time` vs `dayofyear`), it exits 2: put both on the same axis first.
- Labels must match exactly; no overlap exits 2. Put grids together with `coarsen --reference-grid`.
- For an anomaly in mm use `difference`; for one in standard deviations use `standardize-anomaly`.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/percent_of_normal.py -i forecast_week2_total.zarr -i chirps_week2_mean_total.zarr \
  --min-normal "2 mm" -o week2_percent_of_normal.zarr
```
Writes week-2 forecast rainfall as a percent of the CHIRPS mean for the same week, blank where that week normally gets under 2 mm.
