---
name: precip-mjo-filter
description: "Filter a precipitation forecast from any global model (ECMWF IFS, AIFS, GEFS, GFS, ...; ensemble or deterministic, any grid, any step length) into its MJO signal (eastward wavenumbers 0-9, 20-100 days) for every member, with the padded wavenumber-frequency method of Janiga et al. (2018) that olr-wave-filter uses, on an IMERG Late lead-in and climatology. It also writes an MJO check (tight-band and westward fields, net eastward variance against its IMERG normal, tight/MJO ratio), because the filter shows eastward bands even when the rain is not an MJO. Use when a task needs MJO-filtered rainfall from a forecast, the MJO's share of forecast rainfall anomalies, or a rainfall-based MJO to compare with the OLR-based one or between models."
license: MIT
compatibility: Requires Python 3.12 and uv. Reads the daily IMERG archive from the public GCS bucket africa-forecasting-data (HTTPS), newer IMERG Late days from dynamical.org, and (with --bias-correct) Planette's public S3 store; no credentials required.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/precip_mjo_filter.py *)
metadata:
  catalog-group: transforms
---

# precip-mjo-filter

Turns a precipitation forecast into daily MJO-filtered precipitation anomalies on the 1.5° grid, with the observed lead-in included.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/precip_mjo_filter.py -i PRECIP_FORECAST.zarr [-v VAR] \
  [--lat-max 15] [--leadin-days 730] [--window-before 90] [--clim-years 2016-2025] \
  [--tight-band 1-5/30-96] [--bias-correct] [--obs-source URL|DIR|dynamical] [--obs-cache DIR] [--workers 8] -o OUT.zarr
```

### Arguments
- `--input`, `-i` — one forecast (a scalar `time` init and a `step` lead dim), from any model, at **every longitude**.
  - Fetch it with `dynamical-fetch` and a bbox that spans all longitudes, e.g. `--bbox 16/-180/-16/180`. That covers the 15°S–15°N cells; a narrower band needs a matching `--lat-max`.
  - Datasets that work include `ecmwf-ifs-ens-forecast-46-day-daily-1-5-degree`, `ecmwf-aifs-single-forecast`, `ecmwf-aifs-ens-forecast`, `noaa-gefs-forecast-35-day-0-5-degree-virtual` and `noaa-gfs-forecast`.
  - Any evenly spaced longitude grid works. It is area-averaged onto the 1.5° grid, and latitudes may be irregular.
  - Steps of any length work: daily, 6-hourly, or uneven ones with `step_bounds`. Each step covers `[step, next step)`, as `dynamical-fetch` writes them. Steps are averaged into whole UTC days, so a 12 UTC init starts on the next day.
  - A deterministic forecast (no `number` dim) is treated as one member.
- `--variable`, `-v` — precipitation variable. Default: the first of `precipitation_surface`, `average_precipitation_rate_surface` (GEFS), `pr`, `tp`, `precip`, `total_precipitation_24hr`.
  - Units must be a rate: `kg m-2 s-1`, `mm day-1`, `mm h-1` or `m s-1`.
  - A total (`mm`, `kg m-2`, `m`) exits 2.
- `--lat-max` — keep the 1.5° cells with `|lat| <=` this many degrees, between 5 and 15. Default: `15`. Cells the forecast does not cover whole are dropped. 5°S–5°N must be covered.
- `--leadin-days` — IMERG days padded in front of the forecast. Default: `730`. Must be at least 365 + `--window-before`.
- `--window-before` — observed days kept in the output before the first forecast day. Default: `90`.
- `--clim-years` — IMERG years `START-END` used for the annual cycle and the amplitude climate. Default: `2016-2025`. At least 4 years.
- `--tight-band` — the stricter eastward band of the MJO check, `K0-K1/P0-P1` (zonal wavenumbers / periods in days). Default: `1-5/30-96`, which leaves out wavenumber 0 and the 20-30 day periods. Periods must lie between 2 and 100 days.
- `--bias-correct` — subtract a lead-dependent model bias. **ECMWF IFS forecasts only**: an input whose `weather_skills_source` names another model exits 2.
  - The bias is estimated from the Planette ECMWF reforecast `pr` field, at the reforecast years (2006-2024) that fall inside the IMERG period read, near the init's calendar day.
  - IMERG is used as a control variate, and the bias is smoothed over leads.
  - It needs at least 5 such years.
  - Without it, the 100-day high-pass and the eastward band still remove a constant model bias. Only drift over the first days, such as spin-up, gets through.
- `--obs-source` — the daily 1.5° IMERG archive: a base URL or a folder of `imerg_late_<YYYY>.nc` files. Default: `https://storage.googleapis.com/africa-forecasting-data/imerg`.
  - Days the archive lacks come from dynamical.org.
  - `dynamical` reads only from dynamical.org.
- `--obs-cache` — folder for downloaded archive years and dynamical.org IMERG blocks. Default: `~/.cache/chc-skills/imerg`.
- `--workers` — parallel IMERG chunk reads from dynamical.org. Default: `8`. Each worker holds about 1 GB.
- `--output`, `-o` — output Zarr.

### Output
The time axis runs from `--window-before` days before the first forecast day to the last whole forecast day. A boolean `is_forecast(time)` marks the forecast days. The attrs give `forecast_reference_time` (the init, with the hour when it is not 00 UTC), `first_forecast_day` and `forecast_regridding`. Observed days are the same in every member.

The grid is 1.5°, with latitudes south to north. All fields are in `mm day-1`, and positive means wetter than normal.

| Variable | Dims | Meaning |
|---|---|---|
| `precip_anomaly` | number, time, lat, lon | unfiltered anomaly from the IMERG annual cycle (after `--bias-correct`, if given) |
| `precip_mjo` | number, time, lat, lon | MJO-filtered anomaly. Attrs give the band and the all-longitude IMERG std of A and B (`amplitude_std_a`, `amplitude_std_b`). |
| `precip_mjo_obs_only` | time, lat, lon | filtered from observations followed by zeros: the no-forecast baseline |
| `precip_mjo_local_std_a`, `_local_std_b` | lon | seasonal IMERG std of the 5S-5N filtered anomaly A and of its time derivative B |
| `precip_mjo_clim_amp_p90`, `_p99` | phase, lon | seasonal IMERG 90th and 99th percentiles of the local amplitude in each phase. The phase is that of (A, B), with phase 5 = wettest. |
| `precip_mjo_clim_amp_p90_all` | lon | seasonal IMERG 90th percentile of the local amplitude |
| `precip_mjo_tight_5s5n` | number, time, lon | 5S-5N mean anomaly filtered to the tight band (`--tight-band`) |
| `precip_mjo_westward` | number, time, lat, lon | anomaly filtered to the westward mirror of the MJO band (westward k 1-9, 20-100 days), every latitude, for maps beside `precip_mjo` (`plot-precip-mjo-maps`) |
| `mjo_check_net_eastward` | check_window, lon | net eastward variance in `mm2 day-2`: the 5S-5N mean square of eastward k 1-9 minus that of westward k 1-9, 20-100 days (below) |
| `mjo_check_propagating_share` | check_window, lon | (east − west) / (east + west) of the same variances: −1 all westward, 0 standing, +1 all eastward |
| `mjo_check_tight_ratio` | check_window, lon | rms amplitude of the tight band over that of the MJO band |
| `mjo_check_k0_share` | check_window, lon | share of the MJO band's variance at wavenumber 0 (the whole belt wet or dry together) |
| `mjo_check_net_eastward_5s5n` | number, time, lon | net eastward variance over a running 31-day window, per member. Attrs `first_centred_day` and `last_centred_day` bound the days with a full window; outside them it is one-sided. |
| `mjo_check_net_eastward_normal_5s5n` | time, lon | IMERG normal of the running net eastward variance for each calendar day (`--clim-years` less a year at each end, smoothed over ±7 days) |

`check_window` has three values:
- `observed`: the last 90 IMERG days before the forecast.
- `forecast`: every member's forecast days. NaN for forecasts under 20 days.
- `climate`: IMERG days within 60 days of the forecast's calendar day, in `--clim-years` less a year at each end.

The `check_window` values are for 5S-5N, smoothed over ±15° of longitude, and the variances are means over members and days. The run prints them for Africa, the Indian Ocean, the Maritime Continent and the West Pacific.

Net eastward variance is the main check:
- Eastward k 1-9 is `precip_mjo` minus its zonal mean (the zonal mean is its wavenumber-0 part). Each 5S-5N row is squared before the cos(lat)-weighted mean, so signals north and south of the equator don't cancel.
- Strong and moving east gives a large positive value; weak or standing rain gives about 0; westward-moving rain gives a negative value.
- Read it against its normal. In the normal, the MJO's rain shows as a belt from about 50E to 180, strongest over 60-120E. It is near 0 over Africa (Kenya about +0.1 to +0.3) and east of the dateline even in a normal year, so a value there is small in absolute terms.
- It replaces the earlier east/west ratio, which blew up where both variances are small (dry land, east of the dateline) and hid how strong the signal was.

### Notes
- Steps:
  1. The forecast is converted to `mm day-1`, area-averaged onto the 1.5° grid (cos-latitude weighted, exact cell overlaps) and averaged into whole UTC days.
  2. Anomalies are taken from a mean + 4-harmonic IMERG annual cycle.
  3. A 100-day running mean is removed.
  4. The first lead-in year is tapered to zero.
  5. The series is zero-padded to 1461 days.
  6. A 2-D FFT over (time, longitude) is masked to eastward wavenumbers 0-9 and periods of 20-100 days.

  The method is linear, so the mean of `precip_mjo` over `number` is the filtered ensemble mean.
- Observations:
  - The observations are IMERG Late V07 (`nasa-imerg-analysis-late`), satellite rainfall without gauge adjustment.
  - A day is the mean of the 48 half-hours starting 00 UTC, which matches a forecast's UTC-day mean.
  - The 0.1° cells are area-averaged onto the 1.5° grid with exact overlap weights.
  - The daily 1.5° fields for 15S-15N come from the yearly archive in the public bucket (about 6 MB per year). That archive holds what this skill computes from dynamical.org.
  - Days after the archive's end are read from dynamical.org, at about 1 GB of 0.1° half-hourly data per 30 days.
  - IMERG Late runs about a day behind. The lead-in must reach the day before the first forecast day; otherwise the run exits 1 and names the newest usable init.
- Caching and performance:
  - Archive years are cached under `--obs-cache` once complete. The current year is downloaded again on every run.
  - dynamical.org days are cached per 30-day block, including the newest partial block, so rerunning an init needs no IMERG download.
  - With the archive current, a first run on an empty cache takes about a minute: about 65 MB of archive, plus the Planette read with `--bias-correct`.
  - Filtering 101 members takes about 2 minutes. At `--lat-max 15` the output is about 0.8 GB for 101 members × 136 days, half of it the westward field.
  - The MJO check adds an FFT of the 5S-5N mean per member batch and a 5S-5N per-row filter of the IMERG climate record.
  - Regridding reads one member at a time. A 0.25° input is as big as its download, so fetch only the latitudes you need.
- Forecast length changes the result:
  - The series after the last forecast day is zeros, and the filter spreads them into the days before. The same rainfall filtered from a shorter forecast gives a different MJO, most of all in its last week.
  - One ECMWF 46-day ensemble mean (2026-11-28, 15S-15N) cut short, compared with the full run. Each cell is pattern correlation / amplitude ratio:

    | Cut to | Days 1-7 | Days 8-14 | Days 15-21 |
    |---|---|---|---|
    | 10 days | 0.90 / 1.05 | 0.85 / 1.02 (days 8-10) | |
    | 15 days | 0.94 / 1.06 | 0.88 / 1.10 | |
    | 20 days | 0.98 / 1.03 | 0.93 / 1.14 | 0.87 / 1.07 (days 15-20) |
    | 35 days | 0.99 / 1.00 | 0.99 / 1.00 | 0.99 / 1.05 |

  - To compare models, filter them all at the same number of whole days (`is_forecast.sum()`). Cut the longer ones with `dynamical-fetch --max-lead`, which keeps steps up to that lead: for 15 whole days from 00 UTC, use `14D` for daily steps and `14D18h` for 6-hourly ones. Otherwise part of the difference is length, not the models.
  - A forecast of fewer than 20 whole days prints a warning and still runs.
- How this differs from the OLR filter:
  - Daily rainfall is skewed and intermittent, so its MJO band holds a smaller share of the variance than OLR's.
  - Model rainfall biases (such as drizzle, or the Maritime Continent dry bias) feed straight into the anomalies. `--bias-correct` removes their lead-dependent mean for ECMWF IFS, but not errors in amplitude.
  - Precipitation is available from every model, so this filter can compare models that have no OLR (at a common length, see above).
- Errors:
  - Too many days with missing IMERG cells (more than 1%), too few reforecast years, or an IMERG read failure (after retries for transient errors) exits 1.
  - A forecast with NaNs (still publishing) exits 1.
  - A regional bbox, an uneven longitude grid, fewer than 2 whole UTC days, accumulated units, or `--bias-correct` on a non-ECMWF model exits 2.

### Is it an MJO?
The filter keeps only eastward power, so it always shows eastward-moving bands.
- Rain that switches on and off in place is an equal mix of an eastward and a westward wave. The filter keeps the eastward half and draws it as a moving band at about half strength.
- The same happens to an El Niño or IOD background that changes within the 100-day high-pass, to the whole tropics turning wetter or drier together (wavenumber 0, which is inside the MJO band), and to noise.

A filtered "MJO" is a hypothesis to check, not evidence.

**When you report filtered results, always:**
1. Say in one or two sentences that the filtered signal may not be an MJO, and why.
2. Quote the MJO-check line printed for the region asked about, next to its climate value. These suggest it is not mainly an MJO:
   - net eastward variance well below the climate value, or negative. Over 60-90E in September-October 2026 it was +2.1 against a normal of +5.4, and over 34-42E (Kenya) −2.2 against +0.1. RMM showed no MJO then; the only MJO RMM saw that autumn, around 9 November, came with +10.4 against +8.9.
   - tight/MJO amplitude well below the climate value: the power is at wavenumber 0 or at 20-30 days.
   - a k=0 share well above the climate value.
3. Offer the checks below, and run them only if the user asks.

| Check | How | What an MJO looks like |
|---|---|---|
| Does the unfiltered rain move? | `plot-precip-mjo-hovmoller` on this output | The raw wet patch moves east at about 4-8 m/s (35-70° in 10 days). Vertical stripes in the raw panel under diagonal contours mean a standing signal. |
| Does it continue past the Maritime Continent? | the same figure | The band carries on past about 120E into the West Pacific. |
| Is the westward band as strong? | the `west` and `net` panels of that figure, `plot-precip-mjo-maps` (weekly east and west maps side by side, with each week's net eastward variance), and `mjo_check_net_eastward` | The westward field is clearly weaker near the equator. The same wet and dry areas in the east and west maps, at the same time, mean rain pulsing in place. Westward bands 5-15° off the equator are more likely equatorial Rossby waves, a separate westward-moving signal. |
| Does an independent index agree? | `mjo-rmm-index` (OLR and winds from the same init) with `plot-rmm-phase` | RMM amplitude is at least 1, and the phase matches the filtered wet area: Indian Ocean 2-3, Maritime Continent 4-5, West Pacific 6-7, Western Hemisphere and Africa 8-1. It turns anticlockwise about one phase every 5-7 days. RMM stuck in one phase for weeks is a slow background signal. |
| Does the raw anomaly agree? | `precip_anomaly` against `precip_mjo` | A large filtered anomaly over near-normal raw rain was spread in from elsewhere. |
| Are the dry phases real? | the raw panel, around the strongest wet events | A 20-100 day band-pass can't output a lone wet burst: it adds dry lobes 2-4 weeks before and after. Those lobes move east with the burst, so net eastward variance does not flag them. A real suppressed phase has its own dry anomaly in the raw rain, traceable upstream over the Indian Ocean. |

Treat RMM with care too. Since 2014 BoM removes only the previous 120 days' mean, not ENSO, and `mjo-rmm-index` does the same. In strong El Niño, La Niña or IOD years, part of the RMM amplitude is that background, and the phase leans towards its pattern: phases 8-2 in the El Niño autumns of 2015 and 2026.

Be more careful still:
- in August-October, when the northward-moving boreal summer oscillation dominates the Indian Ocean. Neither this 15S-15N filter nor RMM captures it well.
- in strong ENSO or IOD years.
- over the last 3-4 weeks of observations and the end of a forecast.
- when models or members disagree on the phase.

When the checks fail, describe the filtered field as intraseasonal rainfall pulses, and don't time the next wet spell from its phase.

### Example
Fetch GEFS precipitation with the `dynamical-fetch` skill: `--dataset noaa-gefs-forecast-35-day-0-5-degree-virtual --date 2026-10-01 --bbox 16/-180/-16/180 -v average_precipitation_rate_surface -o gefs_2026-10-01.zarr`. Then:
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/precip_mjo_filter.py -i gefs_2026-10-01.zarr -o mjo_precip_gefs_2026-10-01.zarr
```
This writes every GEFS member's MJO-filtered rainfall and the MJO check, 15S-15N, from 90 days before 2026-10-01 to 35 days after. For ECMWF IFS, fetch `-v precipitation_surface` from `ecmwf-ifs-ens-forecast-46-day-daily-1-5-degree` and add `--bias-correct`.
