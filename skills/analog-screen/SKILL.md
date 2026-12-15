---
name: analog-screen
description: "Screen past dates for analogs of an init date, cheapest data first: climate indices (RONI, the west and east IOD box SSTs, any index time series) keep the years closest to the target when the target's signal is strong, then the rainfall of the two weeks before each date ranks the dates of those years, each rainfall source against its own climatology (IMERG with CHIRPS for older years). Prints the kept years for era5-1p5-fetch --years and writes every stage's scores. Use as the first step of an analog forecast, an analog-year composite, or a hindcast of one, before fetching costly fields for the survivors."
license: MIT
compatibility: Requires Python 3.12 and uv. Works on Zarrs from other skills; no network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/screen.py *)
metadata:
  catalog-group: transforms
---

# analog-screen

Cuts the candidate dates for an analog search down in two cheap stages, so costly fields (reforecasts, ERA5 pressure levels) are fetched only for the survivors.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/screen.py --date YYYY-MM-DD \
  [--index IDX.zarr ...] [--index-variable VAR ...] [--rain RAIN.zarr ...] \
  [--years 1981-2022] [--detrend] [--emit years|dates|json] [-o SCORES.zarr]
```

### Arguments
- `--date` — the init date analogs are found for. Its own values (index look-back, the rain before it) must be in the inputs.
- `--index` — Zarr of index time series; every variable with only a `time` dim is an index. Repeat for several; one index spread over several Zarrs is joined. Daily, weekly or monthly.
- `--index-variable` — use only these index variables (repeatable). Default: all.
- `--rain` — gridded daily rainfall Zarr `(time, latitude, longitude)`, any units. Repeat for several sources, **preferred first**: a date takes the first source covering its whole look-back, and the target is scored on that source too.
- `--rain-variable` — the rainfall variable when an input has more than one gridded variable.
- `--years` — history years (`1981-2022`, `1997,2015`). Default: every year the inputs reach.
- `--window-days` — candidates are the dates within this many days of the init's calendar day in each year. Default 21.
- `--index-days` — index look-back: the mean over this many days before the date. Default 30.
- `--index-max-age` — with no index value in the look-back (a monthly index), use the latest one up to this many days older. Default 62.
- `--detrend` — remove a linear trend in year from each index before standardizing. Use for raw SST box means; RONI is already relative.
- `--strong` — an index screens only when the target's \|z\| reaches this. Default 1.0.
- `--keep-years` — years kept by the index screen (ties with the last are kept too). Default 10.
- `--rain-days` — rainfall look-back in days, ending the day before each date. Default 14.
- `--keep` — dates kept. Default 30.
- `--max-per-year` — most kept dates per year. Default 3.
- `--min-sep-days` — kept dates are at least this far apart. Default 7.
- `--holdout-days` — dates this close to the init are never candidates, so a hindcast never sees its own season. Default 183.
- `--emit` — stdout: `years` (default, comma-separated, for `era5-1p5-fetch --years`), `dates` (comma-separated `YYYY-MM-DD`), or `json` (years, dates in rank order, strong indices).
- `--output`, `-o` — optional scores Zarr.

### Method
1. **Indices, per year.** Each index's look-back mean at the init's calendar day in that year (Feb 29 → Feb 28), optionally detrended, is standardized over the history years: the target's z is relative to the same calendar window, so raw values (SST box means) need no separate climatology. Indices with \|z_target\| ≥ `--strong` rank the years by RMS z distance. Without a strong index every year stays. A year lacking a strong index's value is dropped.
2. **Rainfall, per date.** For every candidate date of the kept years: the mean rate over the `--rain-days` before it, square-rooted, standardized cell by cell against its source's climatology (all of that source's candidate dates outside the holdout), interpolated to the first source's grid, then the latitude-weighted RMS distance to the target's field. Rain on or after a date is never used.
3. **Selection.** Dates by rain distance (or each kept year's init date without `--rain`), at most `--max-per-year` per year and `--min-sep-days` apart.

### Output
- stdout as `--emit`; stderr summarizes each stage (strong indices with the target's z, years kept, dates scored).
- `-o` Zarr:
  - dim `year`: `<index>_value` (look-back mean, input units), `<index>_z` (attrs `target_value`, `target_z`, `screens`), `index_distance`, `kept_by_index`.
  - dim `candidate` (coords `candidate_date`, `candidate_year`): `rain_distance`, `rain_source` (1-based `--rain` input), `rank` (1 = closest kept; 0 = not kept).
  - attrs `analog_target_date`, `analog_kept_dates`, `analog_strong_indices`, and the settings.

### Inputs from other skills
- **RONI** (1950–): `iod-enso-fetch --index roni --format data -o roni.zarr`. BoM's weekly IOD and Niño3.4 start only in 2008.
- **West and east IOD boxes** (1959–2023-01-10): ERA5 SST from `era5-1p5-fetch -v sst --bbox 12/45/-12/115` over the look-back window of every year, then `iod-mode-index -v sea_surface_temperature`. It averages raw SST here, so its `*_average_anomaly` variables are raw box means; pass `--index-variable west_indian_ocean_average_anomaly --index-variable east_indian_ocean_average_anomaly` and `--detrend`. The DMI (`iod_mode_index`) is their difference, so leave it out when using both boxes.
- **Rainfall:** IMERG (`dynamical-fetch`, 1998–) first, then `chirps-fetch` (1981–) for older years, each over the region for `init − window − rain-days` to `init + window` of every year. `era5-1p5-fetch -v tp` also works (1959–2023-01-10, model rainfall).

### Notes
- ERA5 here ends on 2023-01-10, so index values from it cover hindcasts only. A live init needs its target values from the same kind of source (the same boxes from another SST product), joined into the same index variable.
- The kept dates can lean towards one end of the window when the season is moving quickly (an early onset matches later dates in other years). A forecast built on them should correct for the seasonal cycle across the window.
- Does not replace `analog-years` yet: that stub stays until `analog-find` builds on this skill.

### Example
```bash
# Init 2019-10-15 (record positive IOD), Kenya, ERA5 boxes and rainfall
uv run ${CLAUDE_SKILL_DIR}/scripts/screen.py --date 2019-10-15 --years 1981-2022 \
  --index iod_boxes.zarr --index-variable west_indian_ocean_average_anomaly \
  --index-variable east_indian_ocean_average_anomaly --index roni.zarr --detrend \
  --rain tp_kenya.zarr --keep 12 --emit dates -o screen.zarr
```
The east box (z −2.5) and west box (+1.7) screen and RONI does not (2019 was near neutral). The years kept are 1982, 1991, 1994, 1997, 2006, 2007, 2011, 2012, 2015 and 2018, with 1997 and 1994 closest. The 12 dates kept come from their rainfall in the two weeks before.
