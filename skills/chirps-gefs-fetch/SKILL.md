---
name: chirps-gefs-fetch
description: "Fetch one CHC CHIRPS-GEFS precipitation forecast (GEFS v12 bias-corrected to CHIRPS3, 0.05° grid, 60S-60N; issued daily, 2001-2019 and 2021 to yesterday) for an issue date as a weather-skills forecast Zarr: 16 daily leads, a 5-, 10-, 15- or 16-day total, or a CHIRPS pentad or dekad, with the anomaly where CHC publishes one, optionally cut to a bbox. Use when a task needs the CHIRPS-GEFS rainfall forecast, or a forecast that extends a CHIRPS series."
license: MIT
compatibility: Requires Python 3.12 and uv. Reads the public CHC archive over FTP (ftp.chc.ucsb.edu) or HTTPS (data.chc.ucsb.edu). No credentials required.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py *)
metadata:
  catalog-group: fetchers
  variables: "precip precip_anomaly"
  availability:
    shape: date
    policy: none
    lag_days: 1
    note: one forecast per issue date, 2001-2019 and 2021 on (no 2020); pentad issues on days 1/6/11/16/21/26, dekad issues on days 1/11/21
---

# chirps-gefs-fetch

Downloads one CHIRPS-GEFS forecast from the CHC archive and writes it as a forecast Zarr of precipitation rates.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --date YYYY-MM-DD [--product daily|5day|10day|15day|16day|pentad|dekad] [--lead 0|1|2] [--bbox N/W/S/E] [-v precip] [-v precip_anomaly] [--protocol https|ftp] [--workers N] -o OUT.zarr
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py [--product P] [--lead L] --probe-latest [PRODUCT]
```

### Arguments
- `--date` — forecast issue date. Required unless probing. pentad needs day 1, 6, 11, 16, 21 or 26; dekad needs day 1, 11 or 21.
- `--product` — `daily`: 16 daily leads from the issue date. `5day`, `10day`, `15day`, `16day`: one total over that many days from the issue date. `pentad`, `dekad`: one CHIRPS calendar period (pentad 6 and dekad 3 run to month end). Default: `daily`.
- `--lead` — periods ahead for `pentad`: 0, 1 or 2 (lead 1 from 2026-11-06 is 11-15 Nov). `dekad` has lead 0 only; other products take no lead. Default: 0.
- `--bbox` — `N/W/S/E`. Keeps every cell that overlaps the box. A box inside Africa (20W-55E, 40S-40N) reads CHC's Africa files, about a tenth of the size, when the product has them. Default: global.
- `--variable`, `-v` — `precip`, `precip_anomaly`; repeat for both. Anomalies exist for `5day`, `10day`, `15day`, `pentad`, `dekad`. Default: `precip`.
- `--protocol` — `https` range-reads only the rows inside `--bbox` from data.chc.ucsb.edu: a 16-day Kenya forecast takes about 25 s. `ftp` downloads each whole file (about 65 MB global, 7 MB Africa) and cuts it locally, about 8 times slower for that request; use it only if HTTPS is blocked. Default: `https`.
- `--workers` — concurrent downloads, at least 1. Default: 4.
- `--probe-latest` — print the latest issue date for `PRODUCT` (default `--product`; with `pentad`, for `--lead`) or `none`, and exit, no `-o`.
- `--output`, `-o` — output Zarr.

### Output
- Dims `(step, latitude, longitude)`, scalar `time` = issue date, `valid_time` = window start per step, latitude ascending, 0.05° cells.
- `daily`: `step` 0-15 days, `data_interval = 1 day`.
- Other products: one `step` at the window start (0 days, or e.g. 5 days for pentad lead 1), with `aggregation_period` and `data_interval` = the window length and `cell_methods: time: mean`.
- `precip` and `precip_anomaly` in `mm day-1`: CHC's window total in mm divided by the window length. Cells the source marks missing (`-9999`) are NaN.
- Attrs: `weather_skills_source = chirps-gefs`, `product`, `initialization_date`, `source_region` (`global` or `africa`), and `lead` for pentad/dekad.

### Notes
- Probe first: a day's forecast is published during its issue day (US Pacific time), so today's may not exist yet.
- Without `--bbox`, `daily` reads 16 global files (about 1 GB) and holds 1.1 GB in memory. Pass a box.
- For window totals in mm, run `convert-to-totals` on the output.
- To extend a CHIRPS pentad or dekad series, take the lowest lead available for each period.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --date 2026-12-09 --product 5day --bbox 5.5/33.5/-5/42.5 -v precip -v precip_anomaly -o chirps_gefs_5day_kenya.zarr
```
Writes the 5-day mean rate and anomaly for 9-13 Dec 2026 over Kenya, read from the Africa files.

## Details

Archive layout, file naming and the FTP / HTTPS paths: [references/REFERENCE.md](references/REFERENCE.md).
