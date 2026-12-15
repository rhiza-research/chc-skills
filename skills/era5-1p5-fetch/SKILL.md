---
name: era5-1p5-fetch
description: "Fetch daily-mean ERA5 reanalysis on the 1.5° grid of the ECMWF extended-range forecasts (1959 to 2023-01-10) from WeatherBench2's public store, as a weather-skills Zarr: daily precipitation, OLR, total column water and vapour, SST, 2 m temperature, winds, humidity and geopotential on 13 pressure levels, soil moisture and more, plus daily max/min. Takes one date range, several windows, or the same window in every year of a range, so decades of one season come in one call. No credentials needed. Use for a long observed record on the forecast grid: analog libraries, climatologies, composites, and matching forecast fields against past weather."
license: MIT
compatibility: Requires Python 3.12 and uv. Reads WeatherBench2's public Zarr (gs://weatherbench2/datasets/era5_daily/) anonymously; no credentials required.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py *)
metadata:
  catalog-group: fetchers
  variables:
    - precip
    - mean_top_net_long_wave_radiation_flux
    - total_column_water
    - sea_surface_temperature
    - u_component_of_wind
    - specific_humidity
---

# era5-1p5-fetch

Reads WeatherBench2's daily ERA5, already regridded to 1.5°, for the days of every requested window, and writes them on one `time` axis.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py -v VAR [-v VAR ...] \
  (--start-time YYYY-MM-DD --end-time YYYY-MM-DD | --window YYYY-MM-DD/YYYY-MM-DD ...) [--years LIST] \
  [--bbox N/W/S/E] [--level HPA ...] -o OUT.zarr
# Variables, aliases, units and levels (no download)
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --list-variables
# Last day in the store (no download)
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --probe-latest
```

### Arguments
- `--variable`, `-v` — WeatherBench2 name or alias; repeat for several. Required. Aliases: `precip` or `tp` (`total_precipitation_24hr`, written as `precip`), `olr` (`mean_top_net_long_wave_radiation_flux`), `tcw` (`total_column_water`), `tcwv`, `sst`, `t2m`, `d2m`, `u10`, `v10`, `msl`, `sp`, `swvl1`, and the pressure-level fields `u`, `v`, `w`, `q`, `t`, `z`. Append `_max` or `_min` (`t2m_max`) for the daily maximum or minimum. An unknown name exits 2 and lists the aliases and names.
- `--start-time`, `--end-time` — one inclusive date range.
- `--window` — an inclusive date range `START/END`; repeat for several. Combines with `--start-time`/`--end-time`.
- `--years` — repeat every window in each of these years, keeping its month, day and length: ranges and lists, e.g. `1981-2022` or `1997,2015`. The window's own year is ignored; a window crossing the new year (`2020-12-15/2021-01-15`) keeps crossing it. A Feb 29 start becomes Feb 28 outside leap years.
- `--bbox` — `N/W/S/E`; W > E crosses the antimeridian. Default: the whole globe.
- `--level` — pressure level in hPa for pressure-level fields; repeat for several. Default: all 13 (50, 100, 150, 200, 250, 300, 400, 500, 600, 700, 850, 925, 1000). Exits 2 when no requested field has levels, or for a level the store lacks.
- `--workers` — parallel chunk reads. Default: 16.
- `--list-variables` — print every variable (name, alias, units, long name, whether it has levels) and the levels on stdout, then exit.
- `--probe-latest` — print the store's last day (`2023-01-10`) on stdout and exit. Takes an optional id that this skill ignores.
- `--output`, `-o` — output Zarr.

### Output
- Dims `(time, latitude, longitude)`, plus `level` (hPa) for pressure-level fields. Daily `time` at 00 UTC; latitude ascending (−90..90), longitude `[-180, 180)` ascending, 1.5° cell centres, the grid of `dynamical-fetch`'s `ecmwf-ifs-ens-forecast-46-day-daily-1-5-degree` and `planette-reforecast-fetch`.
- Each day is the mean of the 24 hourly ERA5 fields valid 00..23 UTC (`cell_methods: time: mean`); `_max` / `_min` are their maximum / minimum. Hourly-mean fluxes such as OLR are the hours ending 00..23 UTC, one hour earlier than a forecast's 00–24 UTC daily mean.
- `precip` (WeatherBench2's `total_precipitation_24hr`) is the day's 00–24 UTC total, written as a `mm day-1` rate (`standard_name` `lwe_precipitation_rate`), so the value is that day's millimetres. It has no `_max` / `_min`.
- Fields in `K` become `degree_Celsius`; `mean_sea_level_pressure` and `surface_pressure` become `hPa`. Other fields keep ERA5 units (`kg m-2`, `m s-1`, `kg kg-1`, `m2 s-2`, `W m-2`, ...) and signs: `mean_top_net_long_wave_radiation_flux` is net downward (negative), so OLR is its negative. ERA5's `total_column_water` matches the forecast's `total_column_water_atmosphere`.
- float32. `data_interval` `1 day`. Global attrs `weather_skills_source = weatherbench2-era5-daily`, `era5_windows` (every window read).

### Notes
- The store ends on 2023-01-10. Days outside 1959-01-01..2023-01-10 are dropped with a stderr warning; none left exits 1. For later days use `arco-era5-fetch` (hourly 0.25°).
- Precipitation is ERA5's model rainfall, not a gauge or satellite analysis: it drizzles too often and misses some extremes, so compare anomalies rather than raw amounts with `chirps-fetch` or IMERG. Summed over 00–24 UTC it matches ARCO-ERA5's hourly totals to within regridding error.
- Performance: every variable is stored as 48-day global chunks, so `--bbox` does not reduce the download; cost grows with the number of 48-day blocks the windows touch. A single-level field for 1981–2022 Sep–Dec (5,124 days) takes about 1–2 minutes. Pressure-level fields carry all 13 levels in each chunk, about 13 times the download of a single-level field, whatever `--level` keeps.
- Read failures (network, GCS) are retried twice when transient, then exit 1 with the cause.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --window 2022-09-01/2022-12-31 --years 1981-2022 \
  --bbox 20/30/-20/120 -v olr -v tcw -o era5_olr_tcw_sep_dec.zarr
```
Writes daily OLR and total column water over the tropical Indian Ocean for September–December of every year 1981–2022.
