---
name: eto-fetch
description: "Fetch daily reference evapotranspiration (ASCE standardized Penman-Monteith: short-grass ETo and tall-alfalfa ETr, mm day-1) from the NOAA PSL archive of Mike Hobbins (the EDDI and FEWS NET reference ET) for a date range and optional region, as a weather-skills Zarr: MERRA-2-forced at 0.5° × 0.625° (global, 1980 to a few months ago), the same downscaled to 0.125° over land, or a more recent NCEP-forced tall-crop series (0.5°, land, 1979 on). Use when a task needs potential or reference evapotranspiration, e.g. for SPEI, water balance or evaporative-demand drought monitoring."
license: MIT
compatibility: Requires Python 3.12 and uv. Reads the public NOAA PSL download server (downloads.psl.noaa.gov) over HTTPS; no credentials required.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py *)
metadata:
  catalog-group: fetchers
  variables: "eto etr"
---

# eto-fetch

Downloads daily reference ET grids from https://downloads.psl.noaa.gov/Projects/RefET/global/ (one file per day) and writes them as one Zarr of `mm day-1` rates.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --start-time YYYY-MM-DD --end-time YYYY-MM-DD [--bbox N/W/S/E] [-v eto] [-v etr] [--product merra2|merra2-fine|ncep] [--workers N] -o OUT.zarr
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py [-v VAR] --probe-latest [PRODUCT]
```

### Arguments
- `--start-time`, `--end-time` — first and last day, inclusive. Required unless probing.
- `--bbox` — `N/W/S/E`; keeps the cells whose centres are inside. W > E crosses the antimeridian. Default: the globe.
- `--variable`, `-v` — `eto` (short reference, 0.12 m grass) and/or `etr` (tall reference, 0.5 m alfalfa). Default: `eto` (`etr` for `ncep`).
- `--product` — `merra2`: MERRA-2-forced, 0.5° × 0.625°, global including oceans, from 1980. `merra2-fine`: the same, downscaled to 0.125° over land (16 MB per day). `ncep`: NCEP-forced `etr` only, 0.5°, land, from 1979, about two months more recent. Default: `merra2`.
- `--workers` — concurrent downloads. Default: 6.
- `--probe-latest` — print the last day with data for `PRODUCT` (default `--product`) and the first `-v` variable, then exit.
- `--output`, `-o` — output Zarr.

### Output
- Dims `(time, latitude, longitude)`, daily at 00 UTC, with `time_bounds`. Latitude runs south to north, longitude −180..180.
- `eto` and/or `etr` in `mm day-1`, `data_interval="1 day"`, with attrs `long_name` and `forcing`. Dataset attrs `weather_skills_source="psl-refet"` and `grid`.

### Notes
- Each day is one file of 1.6 MB (`merra2`), 16 MB (`merra2-fine`) or 4.4 MB (`ncep`), read whole and then cut to `--bbox`. A year of `merra2` takes about 3 minutes; a 1981–2025 record for SPEI takes about 2 hours. Fetch it once by year and `concat`.
- Days after the archive's last file are dropped with a warning. A missing day inside the archive is NaN. A window with no files exits 1.
- `merra2` has small negative values (down to about −0.1 mm day-1) on some cold or humid days. Run `clip-values --min 0` if a later step needs ET ≥ 0.
- `ncep` runs about 8% lower than `merra2` `etr` over southern Africa, so don't mix the two products in one record.
- For SPEI: `aggregate-temporal --period monthly`, then `standardized-index --pet eto` with rainfall on the same grid.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --start-time 2025-01-01 --end-time 2025-12-31 --bbox -8/10/-36/42 -v eto -o eto_sadc_2025.zarr
```
Writes 365 days of MERRA-2 short-crop reference ET over southern Africa on the 0.5° × 0.625° grid.

## Details

These are Hobbins' Generation-0 global reference ET (data_v2, with the corrected MERRA-2 winds) and the NCEP-forced ASCII series. They come from the ASCE-EWRI (2005) standardized Penman-Monteith equation in daily form, with soil heat flux taken as zero. The EDDI drought index is built from the same data.

References:
- Hobbins, M. T. (2016), *Trans. ASABE* 59(2): 561–576, doi:10.13031/trans.59.10975.
- Hobbins et al. (2016), *J. Hydrometeor.* 17: 1745–1761, doi:10.1175/JHM-D-15-0121.1.
- Senay et al. (2008), *JAWRA* 44(4): 969–979, doi:10.1111/j.1752-1688.2008.00195.x.

Contact: psl.data@noaa.gov.
