---
name: fews-net-fetch
description: "Fetch FEWS NET dekadal crop and vegetation monitoring grids from USGS EROS for a date range and optional region of Africa (southern, east, west), as a weather-skills Zarr: the Water Requirement Satisfaction Index (current and end-of-season WRSI, WRSI anomaly versus the median and the previous year, start of season and its anomaly, soil water, season progress; 0.1°, 2001 on) or eVMOD/eVIIRS NDVI (smoothed NDVI, anomaly and percent of the 2003-2022 mean, difference from last year; 375 m, 2003 on). Use when a task needs crop water stress, start of season or vegetation condition for food-security monitoring."
license: MIT
compatibility: Requires Python 3.12 and uv. Reads the public USGS EROS FEWS NET download server (edcintl.cr.usgs.gov) over HTTPS; no credentials required.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py *)
metadata:
  catalog-group: fetchers
  variables: "wrsi wrsi_extended wrsi_anomaly wrsi_anomaly_prev_year soil_water season_progress sos sos_anomaly ndvi ndvi_anomaly ndvi_pct_of_mean ndvi_diff_prev_year"
---

# fews-net-fetch

Downloads the zipped dekadal GeoTIFFs that FEWS NET publishes at https://edcintl.cr.usgs.gov/downloads/sciweb1/shared/fews/web/africa/ and writes them, decoded to physical values, as one Zarr.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --start-time YYYY-MM-DD --end-time YYYY-MM-DD [-v VAR ...] [--region southern|east|west] [--wrsi-season CODE] [--bbox N/W/S/E] [--coarsen N] [--workers N] -o OUT.zarr
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py [-v VAR] [--region R] [--wrsi-season CODE] --probe-latest
```

### Arguments
- `--start-time`, `--end-time` — every dekad overlapping this window. Required unless probing.
- `--variable`, `-v` — repeatable; WRSI and NDVI layers cannot be mixed in one call. Default: `wrsi`.
  - WRSI (`%` unless noted): `wrsi` (current, to this dekad), `wrsi_extended` (end of season, with average rain from here on), `wrsi_anomaly` (extended WRSI as % of the median), `wrsi_anomaly_prev_year` (as % of last year), `soil_water` (% of holding capacity), `season_progress` (% of the growing period elapsed), `sos` (start-of-season dekad, 1–36), `sos_anomaly` (dekads early (+) or late (−) against the average).
  - NDVI: `ndvi` (temporally smoothed), `ndvi_anomaly` (minus the 2003–2022 mean of the dekad), `ndvi_pct_of_mean` (%), `ndvi_diff_prev_year` (minus the same dekad last year).
- `--region` — `southern`, `east` or `west` Africa. Default: `southern`.
- `--wrsi-season` — WRSI run. `southern`: `sa` (maize, Oct–May). `east`: `ee` (maize, long rains Mar–Nov), `et` (maize, short rains Oct–Feb), `ek` (sorghum, belg Mar–Sep), `el` (grains, long rains), `e1` / `e2` (rangeland, short / long rains). `west`: `wa` (millet, May–Nov), `w1` (rangeland). Default: `sa`, `ee` or `wa`.
- `--bbox` — `N/W/S/E`; keeps the cells whose centres are inside. Default: the whole region.
- `--coarsen` — average N × N cells, ignoring NaN (`14` takes NDVI to about 0.05°, `28` to about 0.1°). Default: 1.
- `--workers` — concurrent downloads. Default: 3.
- `--probe-latest` — print the start date of the latest dekad for the first `-v` layer, then exit.
- `--output`, `-o` — output Zarr.

### Output
- Dims `(time, latitude, longitude)`. `time` is the dekad's first day (1st, 11th or 21st), with `time_bounds` to the next dekad and a `dekad` coord (1–36). Latitude runs south to north.
- WRSI layers are the model state at the end of the dekad. NDVI layers are dekadal composites.
- WRSI calls add `season_status`: 0 season started, 1 not started and late, 2 yet to start, NaN outside the model's crop mask. WRSI layers are NaN wherever the season has not started. `season_status` is left out when `--coarsen` > 1.
- Dataset attrs: `weather_skills_source="fews-net"`, `region`, `grid`, `wrsi_season` (WRSI only).

### Notes
- WRSI files exist only for dekads inside the run's season. Dekads without a file are skipped with a warning, and a window with none exits 1.
- A WRSI dekad is one 0.5 MB zip holding every layer. An NDVI dekad is one 65–75 MB zip per layer (about 1.5 minutes each), read whole and then cut to `--bbox`. A season of one NDVI layer is about 2.5 GB, so cut it with `--bbox` and `--coarsen`.
- Read `wrsi` with `sos`: where the season started at the first dekad the model tracks (e.g. dekad 25 in `sa`), the real start may be earlier and WRSI is less reliable.
- WRSI below 50 means crop failure, 50–80 poor to mediocre, 80–100 average to very good. For anomalies, 90–110 % (WRSI) or ±0.05 (NDVI) count as near normal on the FEWS NET maps.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --start-time 2026-10-01 --end-time 2026-11-30 --bbox -9.3/32.5/-17.2/36 -v wrsi -v wrsi_extended -v sos_anomaly -o wrsi_malawi.zarr
```
Writes the southern Africa maize WRSI for Malawi from dekad 28 to 33 of 2026 on the 0.1° grid, with `season_status`.

## Details

The WRSI is the GeoWRSI crop water balance run by USGS EROS with CHIRPS rainfall and the NOAA PSL short-crop reference ET (Hobbins ETos). It is the ratio of actual to required crop evapotranspiration, accumulated from the start of season. The start of season is the first dekad with at least 25 mm of rain, followed by at least 20 mm over the next two dekads. `wrsi_anomaly` compares the extended WRSI with the median over the model's base period.

NDVI comes from the expedited MODIS (eMODIS) record, continued with VIIRS (eVIIRS), at 375 m. The files store bytes: NDVI and the two difference layers as (DN − 100) / 100, the percent of mean as DN; 0 and 255 are no data.

References:
- Senay, G. B. and Verdin, J. (2003), *Can. J. Remote Sens.* 29(6): 687–692.
- Verdin, J. and Klaver, R. (2002), *Hydrol. Process.* 16: 1617–1630.
- USGS EROS, *FEWS SOS, WRSI and SWI zip products* (2025), https://earlywarning.usgs.gov/fews/product/899.
