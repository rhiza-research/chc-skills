# CHC Skills

Climate Hazards Center (CHC) skills for SubC multi-model-ensemble forecasts,
Indian Ocean Dipole (IOD) analysis, analog years, BoM IOD/ENSO observation
graphs, CPC MJO forecast diagrams, NCICS MJO / equatorial-wave maps and
Hovmöllers, OLR equatorial-wave filtering and the RMM MJO index computed from
a forecast (with Hovmöller, phase-rose and phase-diagram plots), Africa ITF
position figures, the DWD ICON-EPS ensemble regridded from its triangular grid, a weighted
multi-model grand ensemble, and CHIRTS-ERA5 observed temperature and heat with the matching
CHIRTS-GEFS Tmax forecast. Built on
[`weather-skills-core`](https://github.com/weather-skills/weather-skills-core)
(`>=0.1.1` from PyPI).

## Skills

| Skill | Role |
| --- | --- |
| [`subc-mme-fetch`](skills/subc-mme-fetch/) | Fetch one SubC global MME outlook (`--outlook 7d\|15d\|30d`; mean + anomaly per variable) as a forecast Zarr. `--probe-latest VAR` gives the latest init and warns when its window has already ended |
| [`chirps-fetch`](skills/chirps-fetch/) | Fetch CHIRPS v3 daily rainfall (0.05°, 1998 on) straight from the CHC data server: the final sat record, then preliminary days after it, read for just the bbox. No credentials |
| [`chirps-gefs-fetch`](skills/chirps-gefs-fetch/) | Fetch one CHIRPS-GEFS precipitation forecast (0.05°, issued daily) by issue date: 16 daily leads, a 5/10/15/16-day total, or a CHIRPS pentad / dekad, with anomalies, as a forecast Zarr of `mm day-1` rates. FTP by default; `--protocol https` reads only the bbox rows |
| [`kmsa-wrf-fetch`](skills/kmsa-wrf-fetch/) | Read one KMSA WRF run (`--product 7day` or `daily`; 3-hourly, ~0.036° Kenya grid) as a forecast Zarr of `tp` rates and `t2m`, or every WRF field with `--product full`, from the private `gs://sheerwater-datalake/kmsa-wrf` mirror. **Private use only: requires `GCLOUD_SERVICE_CREDENTIALS` with read access to that bucket.** |
| [`iod-mode-index`](skills/iod-mode-index/) | Dipole Mode Index (West − East) plus west/east box means from a pre-computed temperature anomaly |
| [`moisture-transport`](skills/moisture-transport/) | Vertically integrated moisture transport (eastward/northward IVT and magnitude), total column water vapour and moisture-flux divergence from q, u, v on pressure levels, integrated only down to the surface pressure (from the input, or derived from msl, t2m and orography) so high terrain is handled correctly |
| [`iod-enso-fetch`](skills/iod-enso-fetch/) | Fetch BoM IOD / ENSO observation or ACCESS-S forecast PNGs, or official index values as a Zarr (`--format data` / `-o *.zarr`) |
| [`siod-index`](skills/siod-index/) | Subtropical Indian Ocean Dipole index (SST anomaly south of Madagascar minus west of Australia), standardized, with phase and sustained events: from NOAA OISST v2.1 monthly SST (1981-09 on, reproduces the RAMP Lab SIOD Monitor) or from any SST-anomaly grid such as a forecast |
| [`circulation-index`](skills/circulation-index/) | Botswana High (500 hPa height, 19–23°S 16–21°E) and Angola Low (850 hPa height in the lowest 5% of the DJF mean over 0–35°S 5–55°E) indices from any geopotential or height Zarr, reanalysis or forecast, with daily-climatology anomalies against a reference |
| [`index-classify`](skills/index-classify/) | Classify the years of any monthly climate index (SIOD, RONI, DMI) as positive / negative / neutral and weak to very strong, from a peak season (e.g. DJF), runs of months beyond a threshold, or reference terciles; prints a table, years or JSON. Reproduces `enso-classify` on RONI |
| [`enso-classify`](skills/enso-classify/) | El Niño / La Niña / neutral and weak–very strong for every ENSO year from RONI (five-season rule, plus DJF-only phase); prints years for composites |
| [`analog-composite`](skills/analog-composite/) | Composite of a seasonal field over analog years: anomaly, percent of average, tercile/quintile frequencies, Wilcoxon and detrended-bootstrap p values |
| [`standardized-index`](skills/standardized-index/) | SPI / SPEI from a monthly Zarr, any accumulation window and reference period: non-parametric (Gringorten), gamma SPI (McKee), or log-logistic SPEI on P − PET (`--pet`) |
| [`era5-1p5-fetch`](skills/era5-1p5-fetch/) | Fetch daily-mean ERA5 on the 1.5° extended-range forecast grid (1959 to 2023-01-10) from WeatherBench2's public store: daily precipitation, OLR, total column water, SST, pressure-level winds/humidity/geopotential and more, for one range, several windows, or one season in every year (`--window` + `--years`). No credentials |
| [`eto-fetch`](skills/eto-fetch/) | Fetch NOAA PSL (Hobbins) daily reference ET: short-grass `eto` and tall-alfalfa `etr` (ASCE Penman-Monteith), MERRA-2-forced 0.5° × 0.625° from 1980 or 0.125° over land, or NCEP-forced `etr` (more recent), for a box and date range. No credentials |
| [`fews-net-fetch`](skills/fews-net-fetch/) | Fetch FEWS NET dekadal grids from USGS EROS for southern, east or west Africa: crop water (WRSI current, extended and anomalies, start of season and its anomaly, soil water, season progress; 0.1°) or eVIIRS NDVI (smoothed, anomaly, percent of mean, difference from last year; 375 m, optional block averaging). No credentials |
| [`smoothed-dry-spell`](skills/smoothed-dry-spell/) | Days in 10-day-smoothed dry spells after CHC onset, per season, from daily rainfall |
| [`heat-days`](skills/heat-days/) | Count days above fixed Tmax thresholds (30/35 °C), hot days above the calendar-day 90th percentile and hot-spell days (3+ in a row), and Excess Heat Factor heatwave days with severe and extreme days, from daily Tmax/Tmin, observed or forecast, against a multi-year reference |
| [`analog-years`](skills/analog-years/) | Analog years for a `--date` (stub: 2026 → 1982, 1994, 1997, 2006, 2015, 2019, 2023; other years error) |
| [`mjo-forecast-fetch`](skills/mjo-forecast-fetch/) | Fetch the latest CPC CLIVAR MJO Wheeler–Hendon phase-space PNG (GEFS, CFS, CMC, JMA, ECMWF 15-day, ECMWF 46-day extended range, BoM) |
| [`ncics-mjo-png`](skills/ncics-mjo-png/) | Fetch an NCICS MJO / equatorial-wave map or Hovmöller PNG (default live Africa 7-day OLR map; `--date` for archive snapshots; `--product hovmoller` for tropics 15S–15N) |
| [`olr-wave-filter`](skills/olr-wave-filter/) | Filter an ensemble OLR forecast (dynamical-fetch, every longitude) into MJO, Kelvin, ER, MRG/TD and low-frequency waves for every member, with a 90-day ERA5 lead-in from the public `africa-forecasting-data` bucket (Janiga et al. 2018; optional reforecast bias correction) |
| [`plot-wave-hovmoller`](skills/plot-wave-hovmoller/) | Time-longitude Hovmöller of `olr-wave-filter` output: NCICS-monitor look, wave-amplitude contours, multi-wave contours, or ensemble agreement on wave activity |
| [`plot-wave-phase`](skills/plot-wave-phase/) | Local wave phase at one longitude (default Kenya, 37.5E): weekly or daily phase roses |
| [`mjo-rmm-index`](skills/mjo-rmm-index/) | Wheeler–Hendon RMM1/RMM2, amplitude and phase for every member, from forecast OLR and u850/u200 with ERA5 EOFs rotated onto BoM's RMM |
| [`plot-rmm-phase`](skills/plot-rmm-phase/) | RMM phase-space diagram of `mjo-rmm-index` output: members on chosen days, ensemble-mean track, observed and BoM tracks |
| [`africa-itf`](skills/africa-itf/) | Fetch the latest NOAA/CPC Africa ITF / ITCZ figure: the continental position map (`--location africa`, default) or the west/east latitude-vs-dekad time series (`west-africa`, `east-africa`, not maps; CPC uses both terms) |
| [`kenya-forecast-fetch`](skills/kenya-forecast-fetch/) | Fetch a published KMSA / Rhiza Kenya forecast grid for one init: native ECMWF S2S precip (~1.5°, 101 members), its ~0.05° weekly and daily downscales (daily as ensemble mean or 101 members), S2S temperatures, humidity and winds, medium-range precip, or GEFS. No credentials |
| [`ensemble-blend`](skills/ensemble-blend/) | Pool two or more model ensembles into one grand ensemble with a weight per model (optionally per week): an equal-weight ensemble whose members repeat in proportion to `w_k / N_k`, or every member once with a `member_weight` coord. For multi-model exceedance probabilities, quantiles and spread |
| [`icon-eps-fetch`](skills/icon-eps-fetch/) | Fetch a DWD ICON-EPS global run (40 members, to 7.5 days: precip, 2 m temperature/dewpoint/humidity, 10 m winds and gusts, cloud cover, surface pressure), regridded from ICON's triangular grid to a regular lat/lon grid. No credentials; past 00 UTC runs over Africa come from the `gs://africa-forecasting-data` archive, the newest from DWD (which keeps only ~24 h) |
| [`ecmwf-04deg-fetch`](skills/ecmwf-04deg-fetch/) | Fetch one CHC-standardized ECMWF 0.4° daily precip ensemble (101 members, 46 lead days) from the private `gs://sheerwater-datalake/ecmwf-0_4/forecast/` archive, reading only the `--bbox` chunks (zarr, concurrently). Needs Google Cloud credentials; licensed data, keep it private |
| [`chirts-era5-fetch`](skills/chirts-era5-fetch/) | Fetch CHC CHIRTS-ERA5 land temperature and heat (0.05°, 1980 to ~6 days ago): daily Tmax, Tmin, heat index, WBGT and VPD as daily, pentad or monthly values for one or more date windows over a box. Reads only the box from the Tmax/Tmin NetCDFs; falls back to the GeoTIFFs when a NetCDF is broken or behind |
| [`chirts-gefs-fetch`](skills/chirts-gefs-fetch/) | Fetch one CHC CHIRTS-GEFS Tmax forecast (0.05°, issued daily): 16 daily leads, 5/10/15-day means, or a pentad (leads 0-2) or dekad, with anomaly and z-score, reading only the `--bbox` chunks |
| [`resolve-chc-region`](skills/resolve-chc-region/) | Bbox and boundary polygon for the Tana River basin, Kenya's KNSDI national outline (plus county lines), the Kenya OND briefing box, East Africa clipped at 15°S, SADC (16 member states, with each state's outline), and the core and regional southern Africa domains of Magadzire et al. (2026), in the same shape as `resolve-region` |
| [`cropland-fetch`](skills/cropland-fetch/) | Global Synergy Cropland Map (cropland around 2010, 15″, CC0) for any box with no setup (Kenya bundled, elsewhere read from the hosted global file), optionally masked to a boundary and aggregated to a coarser grid: cropland fraction (0–1) and area (km²) per cell, for overlaying on `plot` maps |
| [`landscan-population-fetch`](skills/landscan-population-fetch/) | LandScan Global 2026 population (ORNL, 30″, CC BY 4.0) for any box with no setup (Kenya bundled, elsewhere read from the hosted global file), optionally masked to a boundary and summed to a coarser grid: people per cell, per km² and log10 density, for overlaying on `plot` maps |
| [`chc-plot-theme`](skills/chc-plot-theme/) | KMSA and classic CHC plot themes (`--theme kmsa` or `chc`, JSON to save for `plot --theme-file`) and CHC/KMSA rainfall colormaps (`chc_precip_<window>`, `chc_precip_anom_<window>`, `kmsa`; `--for ZARR` picks the window), printed as JSON for a trace's `meta.palette`, plus the KMSA-style Kenya map recipe |
| [`gcs-folder`](skills/gcs-folder/) | List the folder structure of a Google Cloud Storage path (`list.py`, tree or JSON), download files, folders or Zarr stores from it (`download.py`; no credentials for public buckets), and upload files, folders or Zarr stores to one (`upload.py`; needs credentials, never overwrites without `--overwrite`, never deletes) |
| [`early-estimate`](skills/early-estimate/) | CHC Early Estimate style rainfall summary for a window (last N pentads, dekads, months, or a season): total, anomaly, percent of average, gamma SPI and historical rank. Observed rain is continued by forecasts in priority order and optionally by the climatology or historical / analog years (scenarios with tercile probabilities, CHC's SPPP). Reproduces CHC's Kenya GeoTIFFs within 0.03 mm / 0.002 SPI |
| [`rank`](skills/rank/) | Rank each value along a dim (default `time`) among the others, cell by cell: 1 = driest (or wettest with `--descending`), optionally against a reference period, with the count ranked among |

## Quick start

```bash
uv sync --group dev
uv run pytest

# Latest published 7-day SubC init for one variable (stderr warns if its window
# has already ended), then fetch that variable
INIT=$(uv run skills/subc-mme-fetch/scripts/fetch.py --outlook 7d --probe-latest ts)
uv run skills/subc-mme-fetch/scripts/fetch.py --date "$INIT" --outlook 7d -v ts -o /tmp/subc.zarr

# IOD from a temperature-anomaly field (forecast or observations)
uv run skills/iod-mode-index/scripts/iod.py \
  -i /tmp/subc.zarr -v ts_anomaly -o /tmp/iod.zarr

# Latest BoM IOD / ENSO observation graphs, official weekly values, or ACCESS-S forecast plumes
uv run skills/iod-enso-fetch/scripts/fetch.py --index iod -o /tmp/iod.png
uv run skills/iod-enso-fetch/scripts/fetch.py --index iod --format data -o /tmp/iod.zarr
uv run skills/iod-enso-fetch/scripts/fetch.py --index iod --product forecast -o /tmp/iod_fc.png
IOD_INIT=$(uv run skills/iod-enso-fetch/scripts/fetch.py --index iod --product forecast --probe-latest)
uv run skills/iod-enso-fetch/scripts/fetch.py \
  --index iod --product forecast --date "$IOD_INIT" -o /tmp/iod_fc_dated.png

# Moderate-to-strong El Niño years from RONI, then a DJF SPI-3 composite over them
uv run skills/iod-enso-fetch/scripts/fetch.py --index roni -o /tmp/roni.zarr
YEARS=$(uv run skills/enso-classify/scripts/classify.py -i /tmp/roni.zarr --phase el_nino \
  --min-strength moderate --years 1981-2025 --emit years)
uv run skills/standardized-index/scripts/standardize.py -i /tmp/chirps_sadc_monthly.zarr \
  -o /tmp/spi3.zarr --window 3 --reference 1991-2020
uv run skills/analog-composite/scripts/composite.py -i /tmp/spi3.zarr -o /tmp/elnino_djf.zarr \
  --month 2 --years "$YEARS" --year-offset 1 --reference 1991-2020

# Smoothed dry-spell days after onset, October–March seasons
uv run skills/smoothed-dry-spell/scripts/dry_spell.py -i /tmp/chirps_sadc_daily.zarr \
  -o /tmp/dry_spells.zarr --season-start 10-01 --season-end 03-31

# Analog years for 2026 (stub)
uv run skills/analog-years/scripts/analog_years.py --date 2026-09-01

# Latest CPC MJO phase-space diagram (GEFS, bias-corrected by default)
uv run skills/mjo-forecast-fetch/scripts/fetch.py --model gefs -o /tmp/mjo.png

# Latest NCICS Africa 7-day OLR map, tropical OLR Hovmöller, or a dated archive snapshot
uv run skills/ncics-mjo-png/scripts/fetch.py -o /tmp/olr_africa.png
uv run skills/ncics-mjo-png/scripts/fetch.py --product hovmoller -o /tmp/olr_hov.png
uv run skills/ncics-mjo-png/scripts/fetch.py --date 2024-12-30 -o /tmp/olr_africa_20241230.png

# Equatorial waves and the RMM index from one ECMWF 46-day forecast. Fetch the inputs with
# weather-skills-fetchers dynamical-fetch (--dataset ecmwf-ifs-ens-forecast-46-day-daily-1-5-degree
# --date 2026-10-10): OLR (-v net_long_wave_radiation_flux_top_of_atmosphere --bbox 30/-180/-30/180)
# and zonal wind (-v u --bbox 15/-180/-15/180)
uv run skills/olr-wave-filter/scripts/olr_wave_filter.py -i /tmp/olr.zarr -o /tmp/waves.zarr
uv run skills/plot-wave-hovmoller/scripts/plot_wave_hovmoller.py -i /tmp/waves.zarr --style ncics -o /tmp/hov.png
uv run skills/plot-wave-phase/scripts/plot_wave_phase.py -i /tmp/waves.zarr --wave kelvin --kind rose --label Kenya -o /tmp/rose.png
uv run skills/mjo-rmm-index/scripts/mjo_rmm_index.py --olr /tmp/olr.zarr --wind /tmp/u.zarr -o /tmp/rmm.zarr
uv run skills/plot-rmm-phase/scripts/plot_rmm_phase.py -i /tmp/rmm.zarr -o /tmp/rmm.png

# Latest CPC Africa ITF position map (default --location africa; the only map)
uv run skills/africa-itf/scripts/fetch.py -o /tmp/itf_africa.png

# Newest ICON-EPS 00 UTC run: daily precip rates for the coming week over Kenya
uv run skills/icon-eps-fetch/scripts/fetch.py --bbox 5.5/33.5/-5/42.5 -o /tmp/icon_kenya.zarr

# CHIRTS-ERA5 monthly Tmax for two El Niño summers over the southern Africa core domain
uv run skills/chirts-era5-fetch/scripts/fetch.py --product monthly --start-time 2015-12-01 --end-time 2016-02-29 \
  --start-time 2023-12-01 --end-time 2024-02-29 --bbox -15/26.5/-27/36 -o /tmp/chirts_djf.zarr

# Latest CHIRTS-GEFS 16-day Tmax forecast and anomaly over the same box
INIT=$(uv run skills/chirts-gefs-fetch/scripts/fetch.py --probe-latest)
uv run skills/chirts-gefs-fetch/scripts/fetch.py --date "$INIT" --bbox -15/26.5/-27/36 -v tmax -v tmax_anomaly -o /tmp/chirts_gefs.zarr

# Tana River basin bbox + polygon (for clip-region --geojson / plot masks)
uv run skills/resolve-chc-region/scripts/resolve.py "Tana River basin" --geojson /tmp/tana.json

# CHC rainfall colormap sized to a totals Zarr's aggregation_period
uv run skills/chc-plot-theme/scripts/theme.py --colormap chc_precip --for /tmp/totals.zarr
```

If anomalies are not already in the input, compute them first (a climatology
from `clim-fetch` or `summarize-dim`, then `difference`, from weather-skills), then run `iod-mode-index`. To **view**
SST or precip over the Indian Ocean without computing the index, plot those
variables over an Indian Ocean bbox and optionally overlay the west/east
dipole boxes (see `iod-mode-index` SKILL.md).

## Install as a Claude plugin

```bash
./install_agent.sh
# or:
claude plugin marketplace add rhiza-research/chc-skills
claude plugin install rhiza-chc@chc-skills
```

## Layout

Same packaging model as
[`weather-skills`](https://github.com/weather-skills/weather-skills):
canonical skills under `skills/<name>/`, Claude plugin via `.claude-plugin/` +
`agents/`, CLI via `skills-runner`.

See [CONTRIBUTING.md](CONTRIBUTING.md).
