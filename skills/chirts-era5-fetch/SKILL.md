---
name: chirts-era5-fetch
description: "Fetch CHC CHIRTS-ERA5 land temperature and heat data (0.05° grid, 60S-70N, 1980 to about a week ago): daily maximum and minimum 2 m temperature, heat index, wet-bulb globe temperature and vapour pressure deficit, as daily, CHC pentad or monthly values, for one or more date windows and a lat/lon box, as a weather-skills Zarr. Use when a task needs observed high-resolution temperature or heat stress, e.g. hot days, heatwaves, ENSO or analog-year composites of Tmax, or the observed record that matches CHIRTS-GEFS forecasts."
license: MIT
compatibility: Requires Python 3.12 and uv. Reads the public CHC archive over HTTPS (data.chc.ucsb.edu/experimental/CHIRTS-ERA5). No credentials required. Data licence CC BY 4.0.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py *)
metadata:
  catalog-group: fetchers
  variables: "tmax tmin heat_index wbgt vpd"
---

# chirts-era5-fetch

Reads CHIRTS-ERA5 for a box and date windows and writes a gridded Zarr of daily, pentad or monthly values.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --start-time YYYY-MM-DD --end-time YYYY-MM-DD [--start-time ... --end-time ...] --bbox N/W/S/E [-v tmax] [-v tmin] [-v heat_index] [-v wbgt] [-v vpd] [--product daily|pentad|monthly] [--workers N] -o OUT.zarr
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py [--product P] --probe-latest [VARIABLE]
```

### Arguments
- `--start-time`, `--end-time` — first and last day, inclusive. Repeat the pair for several windows (one season in each of several years); they come back on one time axis. Required unless probing.
- `--bbox` — `N/W/S/E`. Keeps every cell that overlaps the box. Default: global (60S-70N). The Zarr is written in blocks of about 128 MB, so any request fits in memory, but a global day is 75 MB per variable before compression and slow to download.
- `--variable`, `-v` — `tmax`, `tmin`, `heat_index`, `wbgt`, `vpd`; repeat for several. Default: `tmax`.
- `--product` — `daily`; `pentad` (CHC pentads starting on days 1, 6, 11, 16, 21, 26, the 6th running to month end); `monthly`. Every period that overlaps a window is returned. Default: `daily`.
- `--workers` — concurrent GeoTIFF reads, at least 1. Default: 4.
- `--probe-latest` — print the last day of the latest `--product` period with data for `VARIABLE` (default `tmax`) or `none`, and exit, no `-o`.
- `--output`, `-o` — output Zarr.

### Output
- Dims `(time, latitude, longitude)`, `time` = period start, latitude ascending, 0.05° cells. Land only: ocean cells are NaN.
- `tmax`, `tmin`, `heat_index`, `wbgt` in `degree_Celsius`; `vpd` in `kPa`. Pentad and monthly values are CHC's means of the daily values.
- `daily` stamps `data_interval = 1 day`; `pentad` and `monthly` write CF `time_bounds`.
- Attrs: `weather_skills_source = chirts-era5`, `product`, and `missing_source_files` listing the dates whose file the archive lacks (left NaN).

### Notes
- Probe per variable: Tmax and Tmin trail real time by about 6 days, heat index and WBGT by 2-3 weeks, VPD by about 6 weeks, and pentad and monthly files trail the daily ones.
- Trailing periods with no data yet are dropped, with a message.
- Tmax and Tmin are read from yearly NetCDF files, reading only the box. Heat index, WBGT and VPD exist only as GeoTIFFs: each step reads full-width rows (about 4 MB per day for southern Africa), so a long daily request of them is slow. Use `--product monthly` or `pentad` for long records.
- For counts of hot days or heatwave days, fetch daily `tmax`.
- The server answers HTTP 429 when hit hard, sometimes for 20 minutes or more; the skill waits and retries once, then stops with an error. Run again later, and keep `--workers` low.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --product monthly --start-time 2015-12-01 --end-time 2016-02-29 --start-time 2023-12-01 --end-time 2024-02-29 --bbox -15/26.5/-27/36 -v tmax -v wbgt -o chirts_djf_elnino.zarr
```
Writes monthly mean Tmax and WBGT for the two El Niño summers (DJF 2015/16 and 2023/24) over the southern Africa core domain.

## Details

The archive keeps Tmax and Tmin as yearly NetCDFs (`{var}/netcdf/daily/CHIRTS-ERA5.daily_Tmax.YYYY.nc`, `pentads/…YYYY.pentads.nc`, one `monthly/…monthly.nc`) and as GeoTIFFs; heat index, WBGT and VPD only as GeoTIFFs (`hi/tifs/daily/YYYY/HI.YYYY.MM.DD.tif`, `pentads/HI.YYYY.MM.P.tif`, `monthly/HI.YYYY.MM.tif`). The current year's NetCDF is rewritten in place and holds every day of the year, with -9999 after the last processed day. When a NetCDF cannot be read, or lacks a requested period, the skill reads the same dates from the GeoTIFFs. A part-year pentad NetCDF (fewer than 72 pentads) is never used: the 2026 file skips pentads and labels the rest in sequence, so by September its labels run two pentads early. Those pentads come from the GeoTIFFs, whose labels match the daily data.

CHIRTS-ERA5 bias-corrects daily ERA5T Tmax to the 1983-2016 CHIRTS monthly mean and variance; Tmin keeps ERA5's daily range. Heat index and WBGT are for the hour of the daily maximum (WBGT derived from the heat index); VPD uses the daily mean humidity. See <https://chc.ucsb.edu/data/chirts-era5> and the archive's `aaa.readme.txt`.
