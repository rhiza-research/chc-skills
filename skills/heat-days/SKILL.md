---
name: heat-days
description: "Count heat days per cell, station or ensemble member from daily maximum (and minimum) temperature, observed or forecast: days above fixed thresholds (30 and 35 °C by default); hot days above the local calendar-day 90th percentile and the days, number and longest of hot spells of 3 or more such days (Perkins and Alexander 2013); and Excess Heat Factor heatwave days with severe and extreme days (Nairn and Fawcett 2015). Percentile and EHF counts need a multi-year daily reference. Use for heat monitoring and outlooks, e.g. season-to-date hot days or heatwave days."
license: MIT
compatibility: Requires Python 3.12 and uv. Works offline on local Zarr files.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/heat.py *)
metadata:
  catalog-group: transforms
---

# heat-days

Turns a daily temperature record into counts of hot days, hot-spell days and heatwave days over a period.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/heat.py -i DAILY.zarr [--start-time YYYY-MM-DD] [--end-time YYYY-MM-DD] [--threshold C ...] [--reference REF.zarr] [--reference-years YYYY-YYYY] [--percentile P] [--window-days N] [--min-run N] [--tmax-var NAME] [--tmin-var NAME] [--daily] -o OUT.zarr
```

### Arguments
- `--input`, `-i` — daily Tmax (and Tmin for EHF) on `time`, or a forecast with daily `step` from one init; gridded or stations; any temperature units. Other dims such as `number` are kept.
- `--start-time`, `--end-time` — days counted. Earlier input days are history only: they complete spells and feed the 30 days EHF looks back over. Default: the whole input.
- `--threshold` — fixed Tmax threshold in °C, counted as days strictly above it; repeat for several. Default: 30 and 35.
- `--reference` — multi-year observed daily Zarr on the same cells (e.g. 1991–2020). Needed for hot days, hot spells and EHF. Default: none (fixed thresholds only).
- `--reference-years` — years of `--reference` to use, `YYYY-YYYY`. Default: all.
- `--percentile` — calendar-day Tmax percentile that defines a hot day. Default: 90.
- `--window-days` — days pooled around each calendar day for that percentile. Default: 15.
- `--min-run` — hot days in a row that make a hot spell. Default: 3.
- `--tmax-var`, `--tmin-var` — variable names. Default: the first of `tmax`, `tasmax`, `mx2t`, `t2m_max`, `temperature_2m_max`, … (and the `tmin` equivalents).
- `--daily` — write daily 0/1 flags (plus daily `ehf` and `ehf_severity`) for the counted days instead of counts.
- `--output`, `-o` — output Zarr.

### Output
Counts in days over the period, on the input's dims without the day axis:
- `days_above_30`, `days_above_35` (one per `--threshold`), `valid_days`.
- With `--reference`:
  - `hot_days`, `hot_spell_days` (hot days in spells of at least `--min-run`), `hot_spells` (spells with a day in the period), `longest_hot_spell` (whole spell length), `tmax_threshold_mean` (°C).
  - With Tmin in both input and reference, also `ehf_heatwave_days`, `ehf_severe_days`, `ehf_extreme_days`, `ehf_max` (K²), `ehf_t95` (°C) and `ehf85` (K²).
- Attrs: `count_period`, `reference_years`.

### Notes
- Use the same product for input and reference, e.g. CHIRTS-ERA5 (`chirts-era5-fetch -v tmax -v tmin`), so thresholds match the data's own climate. Both must be on the same cells.
- EHF needs the 30 days before each counted day: start the input at least 30 days before `--start-time`. Its T95 is meant to come from all days of the reference years. A reference of one season only gives a higher T95 and fewer heatwave days.
- Spells and EHF periods that reach past the last input day are not known yet; they count only once complete. To include a forecast, add the forecast days to the observations (`step-to-time`, then `concat`) and pass the joined record. A forecast alone has no history for EHF.
- CHIRTS-GEFS forecasts carry Tmax only: they give fixed-threshold and percentile counts, not EHF.
- Memory scales with reference days × cells. At 0.05° keep the box to a country, or `coarsen` input and reference first.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/heat.py -i chirts_bwa_2026.zarr --reference chirts_bwa_1991_2020.zarr --start-time 2026-10-01 -o heat_bwa_2026.zarr
```
Counts, from 1 October 2026, days above 30 and 35 °C, hot days and hot-spell days against the 1991–2020 calendar-day 90th percentile, and EHF heatwave days, for each CHIRTS-ERA5 cell over Botswana.

## Details

- Hot spells follow Perkins and Alexander (2013, *J. Climate* 26): three or more days in a row with Tmax above its calendar-day 90th percentile. Here that percentile pools ±7 days of the reference (`--window-days 15`) with linear interpolation.
- Excess Heat Factor (Nairn and Fawcett 2015, *Int. J. Environ. Res. Public Health* 12: 227–253, doi:10.3390/ijerph120100227):
  - Daily mean temperature is T = (Tmax + Tmin) / 2.
  - For the three days starting on day i: EHI_sig = T₃ − T95 and EHI_accl = T₃ − T₃₀, where T₃ is the three-day mean, T95 the reference's 95th percentile of T, and T₃₀ the mean of the 30 days before day i.
  - EHF = EHI_sig × max(1, EHI_accl). Every day of a period with EHF > 0 is a heatwave day.
  - Severity is EHF / EHF85, where EHF85 is the 85th percentile of the reference's positive EHF values. Severe is 1 or more, extreme 3 or more.
  - The paper uses Tmax and Tmin of a 9 am to 9 am day. Calendar-day data such as CHIRTS-ERA5 pair a day's Tmax with the same day's Tmin.
