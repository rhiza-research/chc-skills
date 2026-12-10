---
name: early-estimate
description: "Compute a CHC Early Estimate style rainfall summary for a window such as the last 6 pentads or a season to date: total, anomaly, percent of average, SPI and historical rank, as gridded or station Zarr fields. Observed rain is continued by one or more forecasts in priority order (e.g. CHIRPS-GEFS, then a subseasonal forecast) and optionally by the climatological mean or each historical or analog year's rain, which also gives the chances of a below-, near- or above-normal total. Use to reproduce or extend the CHC Early Estimates, or for season-to-date monitoring and outlooks from any rainfall source."
license: MIT
compatibility: Requires Python 3.12 and uv. Works on Zarrs from other skills; no network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/early_estimate.py *)
metadata:
  catalog-group: transforms
---

# early-estimate

Builds one window's rainfall total from observations, forecasts and a continuation, and compares it with the same window in past years.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/early_estimate.py --obs OBS.zarr [--obs ...] [--forecast FC.zarr ...] (--length "6 pentad" | --start-time YYYY-MM-DD) [--end-time YYYY-MM-DD] [--continuation none|climatology|years] [--continuation-years "1997 2015"] [--reference 1996-2025] [--spi gamma|empirical] [--poa-offset chc] [--min-years 20] [-v precip] -o OUT.zarr
```

### Arguments
- `--obs` — observed rainfall (rate or amount) on `time`, e.g. `chirps-fetch`. Must also hold the window in past years, the climatology's source; repeat to join several Zarrs (one per year is fine).
- `--forecast` — a forecast with one init and a `step` dim (members on `number` kept), on the observation grid. Repeat in priority order: each one fills the days after the previous source ends. Daily, weekly or one-total products work.
- `--length` — the window as CHC calendar periods ending on the end day: `6 pentad`, `3 dekad`, `3 month`, `30 day`. Pentads end on the 5th, 10th, 15th, 20th, 25th and month end.
- `--start-time` — first day of the window, instead of `--length`.
- `--end-time` — last day. Default: the last day the sources cover without a gap (with `--length`, the last whole period). Required with `--continuation`.
- `--continuation` — days after the last source: `none` (exit 2 if any), `climatology` (reference-year mean), or `years` (each historical year's rain on those days, one `scenario` per year). Default: `none`.
- `--continuation-years` — with `years`: only these, e.g. analog years `"1997 2015 2023"`. Default: every year.
- `--reference` — climatology years. Default: `1996-2025` (CHC).
- `--spi` — `gamma` (fitted, as CHC) or `empirical` (Gringorten ranks). Default: `gamma`.
- `--poa-offset` — mm added to both totals in percent of average: `chc` (1 mm per pentad, at most 10) or a number. Default: `chc`.
- `--min-years` — fewest reference years per cell. Default: 20.
- `--variable`, `-v` — rainfall variable. Default: `precip`.
- `--output`, `-o` — output Zarr.

### Output
One `time` (window start, `time_bounds` to the day after the end) with `precip_total`, `precip_observed_total`, `precip_forecast_total` (mm), `precip_average`, `precip_anomaly` (mm), `precip_percent_of_average` (%), `precip_spi`, `precip_rank` (1 = driest among all past years and this one), `precip_rank_count`, `precip_dry_mask` (1 where the average is under 1 mm per pentad; CHC blanks these in maps). With `scenario` or `number` dims: `precip_prob_below/near/above`, the share of outcomes outside or between the reference terciles. Attr `early_estimate_sources` says which days came from where.

### Notes
- CHC recipe: `chirps-fetch` the same window for every year from 1981 (one call per year), then `--length "6 pentad"`. For CHC's "+Forecast" add `--forecast` from `chirps-gefs-fetch --product daily` issued the day after the last observed day and use 3 more pentads (`"9 pentad"` for the 6-pentad map).
- A window crossing 1 January is matched by the year it starts in.
- Put a coarse forecast on the observation grid first (`downscale --reference-grid OBS.zarr`).

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/early_estimate.py --obs chirps_kenya_1981-2026.zarr --forecast chirps_gefs_20261206.zarr --length "9 pentad" -o ee_kenya.zarr
```
Writes CHC's 6-pentad +Forecast estimate over Kenya for 6 Nov – 20 Dec 2026: 30 observed days and 15 forecast days.

## Details

Checked against CHC's GeoTIFFs over Kenya for 6 Nov – 5 Dec 2026 and its +Forecast to 20 Dec: total, anomaly and percent of average agree within 0.03 on average, SPI within 0.002, rank exactly in 96–99% of cells. The rest comes from CHC's rounding of near-equal totals.

Season outlooks (CHC's SPPP): `--start-time` at the season start, `--end-time` at its end, observed rain to date, forecasts next, `--continuation years` for the rest; `precip_prob_*` then give the chance of each tercile. Analog years from `analog-years` or `enso-classify` narrow that to years like this one.
