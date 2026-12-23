---
name: region-facts
description: "Summarize one gridded field (a Zarr variable or a GeoTIFF, local or https) per country and per admin-1 unit as text-ready JSON facts, plus any named zones (a GeoJSON, or groups of admin units such as Karamoja): area-weighted mean, median, 10th and 90th percentiles, the share of each unit's area in classes such as below 75 % or above 110 %, the share of cells with data, and the lowest and highest admin-1 units. Use to turn maps of rainfall anomaly, percent of average, WRSI, NDVI or a forecast into numbers a report writer can cite by place."
license: MIT
compatibility: Requires Python 3.12 and uv. Country outlines from Natural Earth, admin-1 from geoBoundaries (downloaded per country); GDAL reads https GeoTIFFs.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/facts.py *)
metadata:
  catalog-group: transforms
---

# region-facts

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/facts.py --tif https://data.chc.ucsb.edu/.../POA_13PentAccum_2026_p67.tif \
  --name season_poa --describe "CHIRPS 1 Oct-5 Dec 2026, % of 1991-2020 average" --units "% of average" \
  --countries KEN,SOM,ETH,UGA --classes "<50,<75,<90,>110,>125" -o season_poa.json
uv run ${CLAUDE_SKILL_DIR}/scripts/facts.py --zarr cg15_tot.zarr --var precip --name gefs15_total \
  --describe "CHIRPS-GEFS 15-day total, 12-26 Dec 2026" --countries KEN,TZA -o gefs15.json
```

### Arguments
- `--zarr` + `--var` (and `--time-index` when the field has several times), or `--tif` (path or https URL; values ≤ −9999 are no data).
- `--name` — id of the fact block; `--describe` — what the field is, with period and units, for the writer; `--units` when the source carries none; `--source` — a source line carried into the output.
- `--countries` — ISO3 codes, comma separated.
- `--level` — `country`, `admin_1` or `both` (default).
- `--classes` — area shares to report, e.g. `<75,<90,>110`.
- `--zones` — a GeoJSON of extra areas to summarize (livelihood zones, basins); `--zone-field` names the property holding each name (default `name`).
- `--groups` — a JSON file of named areas built from admin units, e.g. `{"Karamoja": {"country": "Uganda", "level": "admin_2", "units": ["Dodoth", "Jie", …]}}`; each is the union of its geoBoundaries units. Use it for the places reports name that are not admin-1 units. An unknown unit fails and lists the known names.
- `--decimals` — rounding of the statistics. Default: 1 (use 2 for NDVI).
- `-o`, `--output` — output JSON.

### Output
JSON with `name`, `describe`, `units`, `source`, `countries` (per country: mean, median, p10, p90, area_pct per class, cells, valid_share), `admin_1` (the same per unit), `lowest_admin_1` / `highest_admin_1` (8 each, by mean), `zones` (one row per `--zones` / `--groups` area) when given, and `preliminary_from` when the Zarr stamps that attr (fews-net-fetch `-latest` layers) and the field read is in the preliminary part; `describe` then ends "(preliminary data from DATE)".

### Notes
- Cells are weighted by cos(latitude); a cell belongs to a unit when its centre is inside.
- `valid_share` is the share of a unit's cells that have data. A crop model (WRSI) masks non-crop areas, so a low share means the statistic covers only part of the unit: say so, or leave it out.
- Percent of average is unstable where the average is small (dry season, deserts): read it with the totals.
