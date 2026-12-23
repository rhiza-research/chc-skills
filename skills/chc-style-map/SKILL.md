---
name: chc-style-map
description: "Draw one field of a gridded weather-skills Zarr as a PNG map in the Climate Hazards Center look (CHIRPS, CHIRPS-GEFS and Early Estimates maps): CHC class palettes for rainfall totals, seasonal and monthly anomalies, percent of average, the USGS soil-moisture percent-of-median classes, and a blue-red temperature-anomaly scale (°C, e.g. eVIIRS land surface temperature), with Natural Earth borders, admin-1 lines, a title, period line and a red note. Use when a report needs a CHC-style map that CHC does not publish for that date or region; for a general Plotly figure use plot."
license: MIT
compatibility: Requires Python 3.12 and uv. matplotlib and cartopy; Natural Earth shapefiles are downloaded on first use.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/render.py *)
metadata:
  catalog-group: figure
---

# chc-style-map

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/render.py -i cg15_tot.zarr --var precip --palette chc_ppt_total \
  --title "CHIRPS3-GEFS 15-Day Total Rainfall (mm)" --period "Dec 12-26 2026" --bbox 18/21/-12/52 -o fig4.png
```

### Arguments
- `-i`, `--input` — a Zarr with a lat/lon grid.
- `--var` — the variable; reduced to 2-D by dropping size-1 dims (pick a time first with `select`).
- `--palette` — `chc_ppt_total` (mm), `chc_precip_anom_season` (mm, ±500), `chc_precip_anom_month` (mm, ±300), `chc_ppt_poa` (% of average, 30–300), `usgs_sm_pct` (% of median, 50–150), `temp_anom` (°C, ±8, white within ±1; a ColorBrewer scale, not a published USGS or CHC legend).
- `--title`, `--period` (printed as "Period: …"), `--note` (red, lower right, e.g. preliminary data).
- `--bbox` — map window N/W/S/E. Default: the grid's extent.
- `--admin` — `1` (default) adds admin-1 lines, `0` leaves them out.
- `-o`, `--output` — output PNG.

### Notes
- Values are drawn in the file's units: convert rates to totals first (`convert-to-totals`), and anomalies come from `difference` against a climatology.
- The palettes are copied from `chc-plot-theme` so the skill runs where `plot` cannot (its Jsonnet engine has no Windows wheel).
