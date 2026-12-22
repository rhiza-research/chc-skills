---
name: tropical-wave-filter
description: "Filter an OLR, precipitation or 850/200 hPa wind (u850, u200, v850) forecast from any global model (ECMWF IFS, AIFS, GEFS, GFS, ...; any grid, step length or ensemble size) into equatorial waves (MJO, Kelvin, equatorial Rossby, MRG/TD) and a low-frequency band, for every member, on an ERA5 (OLR, winds) or IMERG Late (precipitation) lead-in and climatology. The filter works on zonal wavenumbers, so the input must be the whole tropical belt: every longitude, at least 5S-5N (fetch --bbox 16/-180/-16/180). A regional box (Kenya, Africa, Indian Ocean) exits with an error; filter the belt, then narrow the output to the region. With the MJO band it also writes an MJO check (net eastward variance against its observed normal), since the filter shows eastward bands even when the signal is not an MJO. Use for tropical wave forecasts, MJO-filtered OLR, rainfall or winds, Hovmöllers, local wave phase and amplitude (the plot-wave-* and plot-precip-mjo-* skills), or a rainfall-based MJO to compare models."
license: MIT
compatibility: Requires Python 3.12 and uv. Reads the daily ERA5 OLR, ERA5 wind and IMERG archives from the public GCS bucket africa-forecasting-data (HTTPS), newer IMERG Late days and ERA5T-gap forecasts from dynamical.org, and (with --bias-correct) Planette's public S3 store; no credentials required.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/tropical_wave_filter.py *)
metadata:
  catalog-group: transforms
---

# tropical-wave-filter

Turns an OLR, precipitation or wind forecast into daily wave-filtered anomalies on the 1.5° grid, with the observed lead-in included, using the padded wavenumber-frequency method of Janiga et al. (2018).

> **Fetch the whole tropical belt, never a region.** The filter is a 2-D FFT over time and longitude: it separates the waves by zonal wavenumber and by direction (east or west), and those exist only on a full ring around the globe. So the forecast must hold:
> - **every longitude**, on an evenly spaced grid covering all 360°;
> - **at least 5S-5N**, and the latitudes you want out: `--lat-max` (default 15, at most 30) keeps 15S-15N. Fetch `--bbox 16/-180/-16/180` (`31/-180/-31/180` for `--lat-max 30`).
>
> A box over Kenya, East Africa, Africa or the Indian Ocean exits 2, and cannot be made to work by padding or by joining regional pieces. For a regional question, filter the belt first, then narrow down afterwards: `plot-wave-phase --lon`, `plot-precip-mjo-maps --bbox` and the Hovmöller plots' `--highlight-lon` pick the region from the full output, and `clip-region` cuts the output Zarr. The skill reads its own observed lead-in and climatology; only the forecast needs fetching.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/tropical_wave_filter.py -i FORECAST.zarr [-v VAR] [--field olr|precip|u850|u200|v850] \
  [--wind-daily-mean] [--waves W ...] [--lat-max 15] [--leadin-days 730] [--window-before 90] [--clim-years START-END] \
  [--tight-band 1-5/30-96] [--bias-correct] [--obs-source URL|DIR|dynamical] [--obs-cache DIR] [--workers 8] -o OUT.zarr
```

### Arguments
- `--input`, `-i` — one forecast (a scalar `time` init and a `step` lead dim), from any model, covering the **whole tropical belt: every longitude** and at least 5°S–5°N. A regional box exits 2 (see the note above).
  - Fetch it with `dynamical-fetch` and a bbox that spans all longitudes, e.g. `--bbox 16/-180/-16/180` for 15°S–15°N (`31/-180/-31/180` for up to 30°). Don't pass a region's bbox, even when the question is about one region.
  - OLR: `-v net_long_wave_radiation_flux_top_of_atmosphere` from `ecmwf-ifs-ens-forecast-46-day-daily-1-5-degree`, or any model's OLR in `W m-2`.
  - Winds: `-v u` (and/or `-v v`) from the same ECMWF dataset; `dynamical-fetch` keeps the pressure-level dim, from which the skill picks 850 or 200 hPa.
  - Precipitation works from `ecmwf-ifs-ens-forecast-46-day-daily-1-5-degree`, `ecmwf-aifs-single-forecast`, `ecmwf-aifs-ens-forecast`, `noaa-gefs-forecast-35-day-0-5-degree-virtual`, `noaa-gfs-forecast` and others.
  - Any evenly spaced longitude grid works. It is area-averaged onto the 1.5° grid, and latitudes may be irregular.
  - Steps of any length work: daily, 6-hourly, or uneven ones with `step_bounds`. Each step covers `[step, next step)`, as `dynamical-fetch` writes them. Steps are averaged into whole UTC days, so a 12 UTC init starts on the next day.
  - A deterministic forecast (no `number` dim) is treated as one member.
- `--variable`, `-v` — the variable to filter. Default: the first known name in the input:
  - precipitation: `precipitation_surface`, `average_precipitation_rate_surface` (GEFS), `pr`, `tp`, `precip`, `total_precipitation_24hr`;
  - OLR: `olr`, `net_long_wave_radiation_flux_top_of_atmosphere`, `ttr`, `top_net_thermal_radiation`, `mtnlwrf`;
  - wind (with `--field`): `wind_u`, `u`, `u_component_of_wind`, `ua`, or `wind_v`, `v`, `v_component_of_wind`, `va`.
- `--field` — `olr`, `precip`, `u850`, `u200` or `v850`. Default: from the variable's units, for OLR and precipitation only.
  - `W m-2` is OLR. A net top-of-atmosphere flux (negative upward) is sign-flipped to OLR.
  - A rate (`kg m-2 s-1`, `mm day-1`, `mm h-1`, `m s-1`) is precipitation, converted to `mm day-1`.
  - Accumulated units (`J m-2`, `mm`, `kg m-2`, `m`) exit 2: run `deaccumulate` first. A `--field` that disagrees with the units exits 2.
  - Winds need `--field` (their `m s-1` is ambiguous with a precipitation rate); a wind input without it exits 2. The level is picked from a pressure-level dim (`pressure_level`, `level`, `isobaricInhPa`, ...); an input without one is taken to be that level already.
- `--wind-daily-mean` — the wind steps are already daily means, each covering `[step, next step)`. By default, winds without `step_bounds` are instants (ECMWF's pressure levels are 00 UTC instants), interpolated linearly in time and averaged into UTC days: 00 UTC instants a day apart give each day the mean of its two midnights, so 47 instants give 46 days.
- `--waves` — `low`, `mjo`, `kelvin`, `er`, `mrg_td`, `mjo_tight`; repeat for several. Default: the first five. The MJO check runs when `mjo` is included.
  - `mjo_tight` is the `--tight-band` band (default eastward k 1-5, 30-96 days) as a wave of its own: `<field>_mjo_tight` at every latitude, with the same amplitude and phase outputs as the other waves, for latitude-longitude maps of the cleaner MJO signal (`plot-precip-mjo-maps --rows tight`). It drops wavenumber 0 and the 20-30 day periods, so it is smoother and about 20% weaker in amplitude than `<field>_mjo`.
- `--lat-max` — keep the 1.5° cells with `|lat| <=` this many degrees: at least 5, at most 30. Default: `15`. For precip, a value above 15 reads the IMERG record out to 30S-30N, twice the download of 15 or less. Cells the forecast does not cover whole are dropped. 5°S–5°N must be covered.
- `--leadin-days` — observed days padded in front of the forecast. Default: `730`. Must be at least 365 + `--window-before`.
- `--window-before` — observed days kept in the output before the first forecast day. Default: `90`.
- `--clim-years` — observed years `START-END` for the annual cycle and the amplitude climate. Default: `2006-2022` for OLR and winds, `2016-2025` for precip. At least 4 years.
- `--tight-band` — the stricter eastward band of the MJO check, `K0-K1/P0-P1` (zonal wavenumbers / periods in days). Default: `1-5/30-96`, which leaves out wavenumber 0 and the 20-30 day periods. The propagation check (net eastward variance, propagating share) compares this band with its westward mirror. Periods must lie between 2 and 100 days, and K1 must be at least 1.
- `--bias-correct` — subtract a lead-dependent model bias. **ECMWF IFS forecasts only**: an input whose `weather_skills_source` names another model exits 2.
  - The bias is estimated from the Planette ECMWF reforecast `olr`, `pr`, `u` or `v` field (winds: 00 UTC instants averaged in pairs into days), at the reforecast years (2006-2024) that fall inside the observed period read, near the init's calendar day.
  - The observations are used as a control variate, and the bias is smoothed over leads.
  - It needs at least 5 such years.
  - Without it, each band's high-pass and wavenumber limits still remove a constant model bias. Only drift over the first days, such as spin-up, gets through.
- `--obs-source` — the observation archive: a base URL or a folder.
  - OLR: `era5_olr_<YYYY>.nc` files. Default: `https://storage.googleapis.com/africa-forecasting-data/era5`.
  - Winds: `era5_wind_30S30N_<YYYY>.nc` files. Default: `https://storage.googleapis.com/africa-forecasting-data/era5_wind`.
  - Precip: `imerg_late_<YYYY>.nc` files. Default: `https://storage.googleapis.com/africa-forecasting-data/imerg`. Days the archive lacks come from dynamical.org; `dynamical` reads only from there.
- `--obs-cache` — folder for downloaded archive years (and dynamical.org IMERG blocks). Default: `~/.cache/chc-skills/era5` for OLR, `~/.cache/chc-skills/era5_wind` for winds, `~/.cache/chc-skills/imerg` for precip.
- `--workers` — parallel IMERG chunk reads from dynamical.org. Default: `8`. Each worker holds about 1 GB.
- `--output`, `-o` — output Zarr.

| Wave | Zonal wavenumber (+ east) | Period (days) | High-pass (days) | Extra limit |
|---|---|---|---|---|
| `low` | -10..10 | 100..1461 | none | |
| `mjo` | 0..9 | 20..100 | 100 | |
| `kelvin` | 1..14 | 2.5..20 | 20 | Kelvin dispersion, h = 8-90 m |
| `er` | -10..-1 | 10..100 | 100 | n=1 ER dispersion, h = 8-90 m |
| `mrg_td` | -20..0 | 2.5..10 | 20 | |

### Output
`<field>` below is `olr` (in `W m-2`, low = convection), `precip` (in `mm day-1`, high = wet), or `u850`, `u200`, `v850` (in `m s-1`, positive = westerly / southerly); the attr `field` says which. For winds the phase follows the anomaly's sign: phase 5 = westerly (u) or southerly (v).

The time axis runs from `--window-before` days before the first forecast day to the last whole forecast day. A boolean `is_forecast(time)` marks the forecast days. The attrs give `forecast_reference_time` (the init, with the hour when it is not 00 UTC), `first_forecast_day`, `forecast_regridding` and, for OLR and winds, `era5t_gap_days`. Observed days are the same in every member. The grid is 1.5°, with latitudes south to north.

| Variable | Dims | Meaning |
|---|---|---|
| `<field>_anomaly` | number, time, lat, lon | unfiltered anomaly from the observed annual cycle (after `--bias-correct`, if given) |
| `<field>_<wave>` | number, time, lat, lon | wave-filtered anomaly. Attrs give the band and the all-longitude observed std of A and B (`amplitude_std_a`, `amplitude_std_b`). |
| `<field>_<wave>_obs_only` | time, lat, lon | filtered from observations followed by zeros: the no-forecast baseline |
| `<field>_<wave>_local_std_a`, `_local_std_b` | lon | seasonal observed std of the 5S-5N filtered anomaly A and of its time derivative B |
| `<field>_<wave>_clim_amp_p90`, `_p99` | phase, lon | seasonal observed 90th and 99th percentiles of the local amplitude in each phase. The phase is that of the wet-signed (A, B), with phase 5 = most convective. |
| `<field>_<wave>_clim_amp_p90_all` | lon | seasonal observed 90th percentile of the local amplitude |

With `mjo` in `--waves`, also:

| Variable | Dims | Meaning |
|---|---|---|
| `<field>_mjo_tight_5s5n` | number, time, lon | 5S-5N mean anomaly filtered to the tight band (`--tight-band`) |
| `<field>_mjo_westward` | number, time, lat, lon | anomaly filtered to the westward mirror of the MJO band (westward k 1-9, 20-100 days), every latitude, for maps beside `<field>_mjo` (`plot-precip-mjo-maps`, precipitation only). Display only: the propagation check uses the tight band's mirror. |
| `mjo_check_net_eastward` | check_window, lon | net eastward variance, in the field's units squared: the 5S-5N mean square of the tight band (eastward k 1-5, 30-96 days by default) minus that of its westward mirror (below) |
| `mjo_check_propagating_share` | check_window, lon | (east − west) / (east + west) of the same variances: −1 all westward, 0 standing, +1 all eastward |
| `mjo_check_tight_ratio` | check_window, lon | rms amplitude of the tight band over that of the MJO band |
| `mjo_check_k0_share` | check_window, lon | share of the MJO band's variance at wavenumber 0 (the whole belt wetter or drier together) |
| `mjo_check_net_eastward_daily_5s5n` | number, time, lon | net eastward variance for each day, per member (not smoothed; `plot-precip-mjo-maps` averages it per week) |
| `mjo_check_net_eastward_5s5n` | number, time, lon | net eastward variance over a running 31-day window, per member. Attrs `first_centred_day` and `last_centred_day` bound the days with a full window; outside them it is one-sided. |
| `mjo_check_net_eastward_normal_5s5n` | time, lon | observed normal of the running net eastward variance for each calendar day (`--clim-years` less a year at each end, smoothed over ±7 days) |

`check_window` has three values:
- `observed`: the last 90 observed days before the forecast.
- `forecast`: every member's forecast days. NaN for forecasts under 20 days.
- `climate`: observed days within 60 days of the forecast's calendar day, in `--clim-years` less a year at each end.

The `check_window` values are for 5S-5N, smoothed over ±15° of longitude, and the variances are means over members and days. The run prints them for Africa, the Indian Ocean, the Maritime Continent and the West Pacific.

Net eastward variance is the main check:
- It compares the tight band (`--tight-band`, default eastward k 1-5, 30-96 days) with its westward mirror (westward k 1-5, 30-96 days), not the full MJO band with its mirror. In the observed 5S-5N record the tight band is the cleaner propagation test: its eastward/westward variance ratio is 1.9 for ERA5 OLR (2006-2026), 2.3 for u850 and 2.4 for IMERG rainfall, against 1.6, 1.7 and 1.9 for k 1-9, 20-100 days, where shorter periods and higher wavenumbers add westward, ER-like variance. It keeps about 60% of the MJO band's eastward variance (75% for u850).
- The eastward part is the tight band minus its zonal mean (its wavenumber-0 part, if K0 is 0). Each 5S-5N row is squared before the cos(lat)-weighted mean, so signals north and south of the equator don't cancel.
- Strong and moving east gives a large positive value; weak or standing signals give about 0; westward-moving ones give a negative value.
- Read it against its normal. In the precipitation normal, the MJO's rain shows as a belt from about 50E to 180, strongest over 60-120E. It is near 0 over Africa (Kenya about +0.1 to +0.3 mm2 day-2) and east of the dateline, so a value there is small in absolute terms. MJO convection, and with it OLR, is also mostly confined to the warm pool; the MJO's wind signal circles the globe.

### Notes
- Steps:
  1. The forecast is converted to the field's units, area-averaged onto the 1.5° grid (cos-latitude weighted, exact cell overlaps) and averaged into whole UTC days.
  2. Anomalies are taken from a mean + 4-harmonic observed annual cycle.
  3. Each band's running-mean high-pass is removed (none for `low`).
  4. The first lead-in year is tapered to zero.
  5. The series is zero-padded to 1461 days.
  6. A 2-D FFT over (time, longitude) is masked to the band.

  The method is linear, so the mean of `<field>_<wave>` over `number` is the filtered ensemble mean.
- OLR observations:
  - ERA5 daily OLR from the yearly archive (`era5_olr_<YYYY>.nc`, global 1.5°, about 70 MB per year). The bucket is topped up daily from ERA5T, which runs about 5 days behind.
  - Days after the archive's end are filled with the ensemble-mean lead-1 ECMWF forecast from dynamical.org (lead 2-3 if lead 1 is missing), minus the lead bias with `--bias-correct`. The attr `era5t_gap_days` gives how many. At most 15 days are filled; for a later init the run exits 1 and names the newest usable init.
- Wind observations:
  - ERA5 daily-mean u850, u200 and v850 from the yearly 30S-30N archive (`era5_wind_30S30N_<YYYY>.nc`, 1.5°, about 40 MB per year), topped up daily from ERA5T like the OLR archive.
  - It covers 2006 to 2023-01-10 and 2024-09-01 onward. The default lead-in (730 days) therefore works for inits from about September 2026; an earlier init exits 1 and names the missing days (shorten `--leadin-days`, at least 365 + `--window-before`).
  - ERA5T-gap days are the ensemble mean of the ECMWF 00 UTC instants either side of the day (lead 1, else 2-3), as for OLR.
- Precipitation observations:
  - IMERG Late V07 (`nasa-imerg-analysis-late`), satellite rainfall without gauge adjustment.
  - A day is the mean of the 48 half-hours starting 00 UTC, which matches a forecast's UTC-day mean. The 0.1° cells are area-averaged onto the 1.5° grid with exact overlap weights.
  - The daily 1.5° fields for 30S-30N come from the yearly archive in the public bucket (about 11 MB per year); a run reads the latitudes `--lat-max` needs. That archive holds what this skill computes from dynamical.org. Copies made before 2026-12-21 cover only 15S-15N: a cached one is downloaded again when a run needs more, and an `--obs-source` folder that narrow exits 1 for `--lat-max` above 15.
  - A 1.5° daily mean above 500 mm/day is an IMERG Late retrieval spike (values up to 3400 occur, most on 2024-10-17..31). It is NaN in the archive, and the skill masks it the same way in days it reads itself. NaN cells are interpolated in time; more than 1% of days with any NaN cell exits 1.
  - Days after the archive's end are read from dynamical.org, at about 1 GB of 0.1° half-hourly data per 30 days for `--lat-max` 15 or less and 2 GB above, cached separately.
  - IMERG Late runs about a day behind. The lead-in must reach the day before the first forecast day; otherwise the run exits 1 and names the newest usable init.
- Caching and performance:
  - Archive years are cached under `--obs-cache` once complete. The current year is downloaded again on every run. The first OLR run downloads about 1.2 GB for the default 2006-2022 climate plus the lead-in years.
  - dynamical.org IMERG days are cached per 30-day block, including the newest partial block, so rerunning an init needs no IMERG download.
  - Filtering 101 members for the MJO band alone takes about 2 minutes; all five waves take a few minutes more.
  - At `--lat-max 15` each full field (`<field>_anomaly`, `<field>_<wave>`, `<field>_mjo_westward`) is about 0.3 GB for 101 members × 136 days; all five waves with the check write about 2 GB. Use `--waves` to write only what you need.
  - Regridding reads one member at a time. A 0.25° input is as big as its download, so fetch only the latitudes you need.
- Forecast length changes the result:
  - The series after the last forecast day is zeros, and the filter spreads them into the days before. The same forecast filtered at a shorter length gives a different signal, most of all in its last week.
  - One ECMWF 46-day precipitation ensemble mean (2026-11-28, 15S-15N) cut short, compared with the full run. Each cell is MJO pattern correlation / amplitude ratio:

    | Cut to | Days 1-7 | Days 8-14 | Days 15-21 |
    |---|---|---|---|
    | 10 days | 0.90 / 1.05 | 0.85 / 1.02 (days 8-10) | |
    | 15 days | 0.94 / 1.06 | 0.88 / 1.10 | |
    | 20 days | 0.98 / 1.03 | 0.93 / 1.14 | 0.87 / 1.07 (days 15-20) |
    | 35 days | 0.99 / 1.00 | 0.99 / 1.00 | 0.99 / 1.05 |

  - To compare models, filter them all at the same number of whole days (`is_forecast.sum()`). Cut the longer ones with `dynamical-fetch --max-lead`, which keeps steps up to that lead: for 15 whole days from 00 UTC, use `14D` for daily steps and `14D18h` for 6-hourly ones. Otherwise part of the difference is length, not the models.
  - A forecast of fewer than 20 whole days prints a warning and still runs.
- Which field:
  - OLR is the standard field for wave filtering: smooth, and with most of its variance in the wave bands.
  - Winds show each wave's circulation, which confirms that a filtered convective signal is coupled to the flow. Filter each component separately and read them with the OLR or rainfall of the same band:
    - MJO: u850 westerlies under and west of the convection, easterlies east of it, reversed at 200 hPa; the wind signal keeps moving east past the dateline where the convection stops.
    - Kelvin: u on the equator, v near zero.
    - ER: gyres either side of the equator, with v crossing the equator between them.
    - MRG: v850 strongest right on the equator, where OLR shows little. v850 is the field to track MRG waves with.
  - The bands are applied to the full field, not its symmetric or antisymmetric part about the equator, so a band also holds the other waves' signal in the same wavenumbers and periods (for example Kelvin-band v is mostly noise).
  - Daily rainfall is skewed and intermittent, so its wave bands hold a smaller share of the variance. Model rainfall biases (drizzle, the Maritime Continent dry bias) feed straight into the anomalies; `--bias-correct` removes their lead-dependent mean for ECMWF IFS, but not errors in amplitude.
  - Precipitation is available from every model, so it can compare models that have no OLR (at a common length, see above).
- Errors:
  - Too many days with missing observed cells (more than 1%), a missing archive year or hole, an IMERG archive narrower than `--lat-max`, too few reforecast years, or an observation read failure (after retries for transient errors) exits 1.
  - A forecast with NaNs (still publishing) exits 1.
  - A regional bbox (anything short of every longitude), a forecast that misses part of 5S-5N, an uneven longitude grid, fewer than 2 whole UTC days, accumulated units, or `--bias-correct` on a non-ECMWF model exits 2. For a regional bbox, re-fetch the whole belt rather than retrying with other options.

### Is it an MJO?
The MJO band keeps only eastward power, so it always shows eastward-moving bands.
- A signal that switches on and off in place is an equal mix of an eastward and a westward wave. The filter keeps the eastward half and draws it as a moving band at about half strength.
- The same happens to an El Niño or IOD background that changes within the 100-day high-pass, to the whole tropics turning wetter or drier together (wavenumber 0, which is inside the MJO band), and to noise.

A filtered "MJO" is a hypothesis to check, not evidence. The other bands have the same caveat for their own direction and periods.

**When you report MJO-filtered results, always:**
1. Say in one or two sentences that the filtered signal may not be an MJO, and why.
2. Quote the MJO-check line printed for the region asked about, next to its climate value. These suggest it is not mainly an MJO:
   - net eastward variance well below the climate value, or negative. In precipitation over 60-90E and over Kenya in September-October 2026 it was well below normal, and RMM showed no MJO then; the only MJO RMM saw that autumn, around 9 November, came with net eastward variance above normal.
   - tight/MJO amplitude well below the climate value: the power is at wavenumber 0 or at 20-30 days.
   - a k=0 share well above the climate value.
3. Offer the checks below, and run them only if the user asks.

| Check | How | What an MJO looks like |
|---|---|---|
| Does the unfiltered signal move? | `plot-precip-mjo-hovmoller` (precipitation) or `plot-wave-hovmoller` on this output | The raw wet (low-OLR) patch moves east at about 4-8 m/s (35-70° in 10 days). Vertical stripes in the raw panel under diagonal contours mean a standing signal. |
| Does it continue past the Maritime Continent? | the same figure | The band carries on past about 120E into the West Pacific. |
| Is the westward band as strong? | the `west` and `net` panels of `plot-precip-mjo-hovmoller`, `plot-precip-mjo-maps` (weekly east and west maps side by side, with each week's net eastward variance), and `mjo_check_net_eastward` | The westward field is clearly weaker near the equator. The same wet and dry areas in the east and west maps, at the same time, mean a signal pulsing in place. Westward bands 5-15° off the equator are more likely equatorial Rossby waves (`er`). |
| Does an independent index agree? | `mjo-rmm-index` (OLR and winds from the same init) with `plot-rmm-phase` | RMM amplitude is at least 1, and the phase matches the filtered wet area: Indian Ocean 2-3, Maritime Continent 4-5, West Pacific 6-7, Western Hemisphere and Africa 8-1. It turns anticlockwise about one phase every 5-7 days. RMM stuck in one phase for weeks is a slow background signal. |
| Does the raw anomaly agree? | `<field>_anomaly` against `<field>_mjo` | A large filtered anomaly over a near-normal raw field was spread in from elsewhere. |
| Are the dry phases real? | the raw panel, around the strongest wet events | A 20-100 day band-pass can't output a lone wet burst: it adds dry lobes 2-4 weeks before and after. Those lobes move east with the burst, so net eastward variance does not flag them. A real suppressed phase has its own dry anomaly in the raw field, traceable upstream over the Indian Ocean. |

Treat RMM with care too. Since 2014 BoM removes only the previous 120 days' mean, not ENSO, and `mjo-rmm-index` does the same. In strong El Niño, La Niña or IOD years, part of the RMM amplitude is that background, and the phase leans towards its pattern: phases 8-2 in the El Niño autumns of 2015 and 2026.

Be more careful still:
- in August-October, when the northward-moving boreal summer oscillation dominates the Indian Ocean. Neither this 15S-15N filter nor RMM captures it well.
- in strong ENSO or IOD years.
- over the last 3-4 weeks of observations and the end of a forecast.
- when models or members disagree on the phase.

When the checks fail, describe the filtered field as intraseasonal pulses, and don't time the next wet spell from its phase.

### Examples
ECMWF OLR waves: fetch with the `dynamical-fetch` skill, `--dataset ecmwf-ifs-ens-forecast-46-day-daily-1-5-degree --date 2026-10-10 --bbox 16/-180/-16/180 -v net_long_wave_radiation_flux_top_of_atmosphere -o olr_2026-10-10.zarr`. Then:
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/tropical_wave_filter.py -i olr_2026-10-10.zarr --bias-correct -o waves_2026-10-10.zarr
```
This writes every member's MJO, Kelvin, ER, MRG/TD and low-frequency filtered OLR and the MJO check, 15S-15N, from 90 days before 2026-10-10 to 46 days after. Plot them with `plot-wave-hovmoller` or `plot-wave-phase`.

GEFS rainfall MJO: fetch `--dataset noaa-gefs-forecast-35-day-0-5-degree-virtual --date 2026-10-01 --bbox 16/-180/-16/180 -v average_precipitation_rate_surface -o gefs_2026-10-01.zarr`. Then:
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/tropical_wave_filter.py -i gefs_2026-10-01.zarr --waves mjo -o mjo_precip_gefs_2026-10-01.zarr
```
Plot it with `plot-precip-mjo-hovmoller` or `plot-precip-mjo-maps`.

ECMWF MRG waves in v850: fetch `--dataset ecmwf-ifs-ens-forecast-46-day-daily-1-5-degree --date 2026-12-07 --bbox 31/-180/-31/180 -v v -o v_2026-12-07.zarr`. Then:
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/tropical_wave_filter.py -i v_2026-12-07.zarr --field v850 --waves mrg_td --lat-max 20 -o mrg_v850_2026-12-07.zarr
```
This writes `v850_mrg_td` and `v850_anomaly`. The plot skills read only `olr_*` or `precip_*` names so far.
