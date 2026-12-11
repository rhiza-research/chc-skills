---
name: circulation-index
description: "Compute the Botswana High index (500 hPa geopotential height over 19-23S, 16-21E) and the Angola Low index (850 hPa height inside the lowest 5% of the December-February mean 850 hPa height over 0-35S, 5-55E) from any gridded geopotential or geopotential height Zarr, reanalysis or forecast, keeping its time, lead and member dims, with daily-climatology anomalies when a multi-year reference is given. Use to monitor or forecast the strength of these two southern African summer rainfall drivers."
license: MIT
compatibility: Requires Python 3.12 and uv. Works offline on local Zarr files.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/circulation.py *)
metadata:
  catalog-group: transforms
---

# circulation-index

Reduces gridded 500 and 850 hPa heights to the Botswana High and Angola Low index series.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/circulation.py -i Z.zarr [-v VAR] [--index botswana-high] [--index angola-low] [--reference REF.zarr] [--reference-years YYYY-YYYY] [--window-days N] [--mask-percentile P] -o OUT.zarr
```

### Arguments
- `--input`, `-i` — gridded Zarr with `latitude` and `longitude` covering 0–35°S, 5–55°E, holding geopotential height (`m`, `gpm`) or geopotential (`m2 s-2`, divided by g = 9.80665) at 500 hPa (Botswana High) and 850 hPa (Angola Low). Levels are read from a pressure dim (`level`, `pressure_level`, `vertical`, … in hPa or Pa) or from names ending `_500hpa` / `_850hpa`. Other dims (`time`, `step`, `number`) are kept.
- `--variable`, `-v` — the field to use, when the input has several. Default: every field is searched for the level.
- `--index` — `botswana-high` and/or `angola-low`; repeat for both. Default: both.
- `--reference` — multi-year Zarr of the same field with a `time` dim, ideally daily means, e.g. 30 October–March seasons. Gives a climatology for each day of the year, and the cells of the Angola Low mask (from its December–February mean). Default: none (no anomalies; mask from the input).
- `--reference-years` — climatology years within `--reference`, `YYYY-YYYY`. Default: all.
- `--window-days` — days pooled around each day of the year for the climatology mean and standard deviation. Default: 31.
- `--mask-percentile` — Angola Low mask is the lowest P % of cells. Default: 5.
- `--output`, `-o` — output Zarr.

### Output
- `botswana_high`, `angola_low` (m) on the input's non-spatial dims. Higher `botswana_high` is a stronger high. Lower `angola_low` is a deeper low.
- With `--reference`: `<index>_anomaly` (m) and `<index>_std` (anomaly / daily standard deviation), against the climatology of the valid date (init + step for forecasts). Dataset attr `reference_years`.
- `angola_low_mask` (latitude, longitude): 1 on the averaged cells.

### Notes
- Input sources: reanalysis daily means (`era5-1p5-fetch -v z --level 500 --level 850`, to 2023-01-10), recent analyses, or forecasts. The ECMWF IFS-ENS 0.25° forecast (`dynamical-fetch`, `geopotential_height_500hpa`, `geopotential_height_850hpa`, leads 0–18 h of each daily init) stands in for an analysis of the current season. The 46-day 1.5° ECMWF forecast has 10 levels for extended range.
- Average sub-daily values to daily means first (`aggregate-temporal`). The 850 hPa height over the Kalahari and Angola has a strong daily cycle.
- When input and reference come from different models, part of the anomaly is the model's mean bias. A reference from the same model's hindcasts removes it.
- The mask is fixed by the reference, or the input's own December–February mean. Pass the same `--reference` for every run so the indices compare. A reference on another grid is mapped to the input's cells by nearest cell centre.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/circulation.py -i ifs_gh_dec2026_daily.zarr --reference era5_z_1991_2020_octmar.zarr --reference-years 1991-2020 -o circ_dec2026.zarr
```
Writes both indices for every init, lead and member of the forecast, with anomalies against the 1991–2020 ERA5 daily climatology.

## Details

- Botswana High: the mid-tropospheric anticyclone over Botswana and Namibia in summer. A strong high suppresses convection and is linked to dry, hot conditions, especially in El Niño summers. Index from Driver and Reason (2017), using the box given in the papers that cite it. Driver, P. and Reason, C. J. C. (2017), *Int. J. Climatol.* 37: 570–581.
- Angola Low: the low over Angola, a heat low in early summer and a moist tropical low from midsummer. A deep low draws moisture to the subcontinent and is linked to wetter conditions. Index from Munday and Washington (2017, section 4.2): the mean 850 hPa height in the lowest 5% of December–February mean heights in 0–35°S, 5–55°E. *J. Geophys. Res. Atmos.* 122: 861–877, doi:10.1002/2016JD025736.
- ERA5 1.5° check, 1991–2020: the mask covers 12–24°S, 15–24°E. December–February means were positive for both indices (stronger high, shallower low) in all five El Niño summers tested, from +0.2 to +1.3 standard deviations, largest in 1997/98 and 2015/16. Both were negative in most La Niña summers. The two seasonal indices correlate at 0.91, because both follow the warmth of the whole troposphere, so read them together rather than as independent drivers.
- Howard and Washington (2018, *J. Climate* 31: 7147, doi:10.1175/JCLI-D-18-0017.1) count heat-low and tropical-low days from 800 hPa vorticity and 700 hPa static stability. That needs winds and temperature at several levels and is not computed here.
