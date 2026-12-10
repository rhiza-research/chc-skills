---
name: chirts-gefs-fetch
description: "Fetch one CHC CHIRTS-GEFS maximum-temperature forecast (GEFS anomalies rescaled onto the CHIRTS-ERA5 climatology, 0.05° land grid, 60S-70N; issued daily, 2000-2019 and 2021 to two days ago) for an issue date as a weather-skills forecast Zarr: 16 daily leads, a 5-, 10- or 15-day mean, or a CHC pentad or dekad, with the anomaly and z-score, optionally cut to a bbox. Use when a task needs a high-resolution Tmax or heat forecast, e.g. hot-day outlooks, or a forecast that extends a CHIRTS-ERA5 series."
license: MIT
compatibility: Requires Python 3.12 and uv. Reads the public CHC archive over HTTPS (data.chc.ucsb.edu/products/CHIRTS-GEFS/v1). No credentials required.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py *)
metadata:
  catalog-group: fetchers
  variables: "tmax tmax_anomaly tmax_zscore"
---

# chirts-gefs-fetch

Reads one CHIRTS-GEFS Tmax forecast for a box and writes it as a forecast Zarr.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --date YYYY-MM-DD [--product daily|5day|10day|15day|pentad|dekad] [--lead 0|1|2] [--bbox N/W/S/E] [-v tmax] [-v tmax_anomaly] [-v tmax_zscore] -o OUT.zarr
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py [--product P] [--lead L] [-v V] --probe-latest [PRODUCT]
```

### Arguments
- `--date` — forecast issue date. Required unless probing. pentad needs day 1, 6, 11, 16, 21 or 26; dekad needs day 1, 11 or 21.
- `--product` — `daily`: 16 daily leads from the issue date. `5day`, `10day`, `15day`: one mean over that many days from the issue date. `pentad`, `dekad`: one CHC calendar period (pentad 6 and dekad 3 run to month end). Default: `daily`.
- `--lead` — periods ahead for `pentad`: 0, 1 or 2 (lead 1 from 2026-12-06 is 11-15 Dec). `dekad` has lead 0 only; other products take no lead. Default: 0.
- `--bbox` — `N/W/S/E`. Keeps every cell that overlaps the box, reading only those. Default: global (`daily` is then 1.2 GB in memory).
- `--variable`, `-v` — `tmax`, `tmax_anomaly`, `tmax_zscore`; repeat for several. Default: `tmax`.
- `--probe-latest` — print the latest issue date for `PRODUCT` (default `--product`; with `pentad`, for `--lead`; for the first `-v`) or `none`, and exit, no `-o`.
- `--output`, `-o` — output Zarr.

### Output
- Dims `(step, latitude, longitude)`, scalar `time` = issue date, `valid_time` = window start per step, latitude ascending, 0.05° cells. Land only: ocean cells are NaN.
- `daily`: `step` 0-15 days, `data_interval = 1 day`. Other products: one `step` at the window start (0 days, or e.g. 5 days for pentad lead 1) and `data_interval` = the window length.
- `tmax` in `degree_Celsius`; `tmax_anomaly` in `delta_degC` (against the CHIRTS-GEFS climatology of the same window and season); `tmax_zscore` unitless (anomaly over its standard deviation).
- Attrs: `weather_skills_source = chirts-gefs`, `product`, `initialization_date`, and `lead` for pentad/dekad.

### Notes
- Probe first: forecasts appear about two days after their issue date.
- Daily `tmax_anomaly` starts in 2026; daily `tmax` in 2003; the other products and daily `tmax_zscore` in 2000. There are no 2020 forecasts.
- The forecast is a single deterministic field (no members).
- To extend a CHIRTS-ERA5 pentad or dekad series, take the lowest lead available for each period.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --date 2026-12-08 --bbox -15/26.5/-27/36 -v tmax -v tmax_anomaly -o chirts_gefs_daily_core.zarr
```
Writes 16 daily Tmax leads (8-23 Dec 2026) and their anomalies over the southern Africa core domain.

## Details

Archive layout: `{folder}/global/{data|anom|zscore}/netcdf/YYYY/MM/ctg_tmax_{stamp}.nc`, where folder is `daily_16day`, `05_day`, `10_day`, `15_day`, `pentad_lead_{0,1,2}` or `dekad_lead_0`, and stamp is the issue date (`2026.12.08`) or, for pentad and dekad, the target period (`2026.12.3`). Files are gzip-chunked NetCDF4, read by HTTP range requests. The forecast is `CE5_clim + [r + λ(1 − r)] · clip(std_CE5 / std_MBC) · MBC_anom`: the GEFS anomaly, damped by its skill and rescaled onto the CHIRTS-ERA5 climatology (formula in each file's attributes).
