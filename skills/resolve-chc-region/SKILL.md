---
name: resolve-chc-region
description: "Resolve a bundled CHC region to an N/W/S/E bbox and optionally its boundary GeoJSON: the Tana River basin, Kenya's official KNSDI national outline and 47 county boundaries, the Kenya OND briefing box (central and eastern Kenya), East Africa cut off at 15°S, SADC (the 16 member states, with each state's outline), and the core and regional southern Africa domains of the CHC ENSO-impact study (Magadzire et al. 2026). Use whenever a task names the Tana River basin or catchment, needs Kenya's boundary or county lines on a map, names the Kenya OND region or a CHC East Africa view, or names SADC or a southern Africa briefing domain."
license: MIT
compatibility: Requires Python 3.12 and uv.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/resolve.py *)
metadata:
  catalog-group: agent-tooling
---

# resolve-chc-region

Prints a region's bbox and writes its polygon, in the same form as weather-skills `resolve-region`.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/resolve.py NAME [--geojson PATH] [--counties-geojson PATH] [--countries-geojson PATH]
```

### Arguments
- `NAME` — region name or alias, case-insensitive:

  | Region | Aliases | bbox `N/W/S/E` |
  |---|---|---|
  | `Tana River basin` | `Tana basin`, `Tana River catchment`, `Tana catchment` | `0.48/36.5972/-3.0402/41.5605` |
  | `Kenya` (KNSDI) | `KEN`, `Kenya KNSDI`, `Kenya counties` | `5.4141/33.9098/-4.7053/41.906` |
  | `Kenya OND region` (5°S–5°N, 36.5–42°E) | `Kenya OND`, `Kenya OND box`, `Kenya OND briefing box`, `OND Kenya`, `Central-Eastern Kenya`, `Central and Eastern Kenya`, `CE Kenya` | `5.0/36.5/-5.0/42.0` |
  | `East Africa` (south to 15°S) | — | `17.9983/21.9035/-15.0/51.1339` |
  | `SADC` (16 member states) | `SADC region`, `Southern African Development Community` | `5.3121/11.7217/-34.7857/57.792` |
  | `Southern Africa core domain` (26.5–36°E, 27–15°S) | `Southern Africa core`, `SA core`, `SA core domain` | `-15.0/26.5/-27.0/36.0` |
  | `Southern Africa regional domain` (12.5–42.5°E, 35–15°S) | `Southern Africa regional`, `SA regional`, `SA regional domain` | `-15.0/12.5/-35.0/42.5` |
- `--geojson` — write the boundary as a one-feature `FeatureCollection`, for clipping or a plot mask or outline.
- `--counties-geojson` — Kenya only: write the 47 county polygons as one `FeatureCollection` (properties `county_index`, `source`; no county names), for a plot outline layer.
- `--countries-geojson` — SADC only: write the 16 member states as one `FeatureCollection` (properties `iso3`, `name`, `region_name`, `level`, `country`, `source`), for country outlines or `label-group --geojson PATH --property iso3` to average by country.

### Output
- stdout: `N/W/S/E` in decimal degrees.
- stderr: `Wrote boundary polygon: PATH` / `Wrote county boundaries: PATH` / `Wrote member-state boundaries: PATH`.
- `--geojson`: a Polygon (Kenya and East Africa: MultiPolygon) with properties `iso3`, `name`, `region_name`, `level` (`basin`, `country`, `custom`, or `region`), `country`, `source`, `bbox`, and `area_km2` for the basin and Kenya.

### Notes
- Bare `Tana River` exits 2: it could be the basin or Tana River County. For the county, use `resolve-region kenya-tana_river`; ask the user when unclear.
- Other names exit 2. Countries, single counties, multi-country regions, and landmarks go to `resolve-region`. Do not send a basin name there: it has no basins and its Nominatim fallback returns an unrelated one.
- The Tana outline (~126,000 km²) is larger than HydroBASINS (~95,250 km²), so basin totals differ from other basin products; say which outline you used.
- Bare `Southern Africa` exits 2: pass `SADC`, a domain above, or use `resolve-region "Southern Africa"` for the five-country UN subregion (South Africa, Namibia, Botswana, Lesotho, Eswatini).
- The SADC bbox reaches 57.8°E for Mauritius and the Seychelles; for the mainland and Madagascar use `5.5/11.5/-35/50.5`, or the regional domain.
- This `East Africa` stops at 15°S; `resolve-region "Eastern Africa"` is the full UN grouping down to Madagascar and Zimbabwe.

### Example
```bash
BBOX=$(uv run ${CLAUDE_SKILL_DIR}/scripts/resolve.py "Tana River basin" --geojson tana.json)
```
Sets `BBOX` to `0.48/36.5972/-3.0402/41.5605` and writes the basin polygon, ready to fetch over the bbox and clip with `tana.json`.

## Details

Each region is `data/<key>.geojson`, a one-feature FeatureCollection whose properties are what `--geojson` writes; the script adds only `bbox`. To add a region, add its file and list its names in `REGIONS` in `scripts/resolve.py`.

- **Tana River basin** (`tana_river_basin.geojson`): converted from a supplied `Tana Basin.shp` (WGS84) that came with no metadata, so the delineating agency is not recorded; `source` says "User-supplied". It reaches ~41.56°E along the Kenya–Somalia border. Rounded to 4 decimals (~11 m).
- **Kenya** (`kenya.geojson`, `kenya_counties.geojson`): from the Kenya National Spatial Data Infrastructure (KNSDI) `Kenya_Counties_KNSDI.shp`, which has no attribute table. Coverage-simplified at 0.001° (~100 m) so neighbouring counties still meet, rounded to 4 decimals. The national outline is the union of the counties without the sliver holes between them. `area_km2` (~591,500) is from the unsimplified source.
- **Kenya OND region** (`kenya_ond_region.geojson`): the plain rectangle used as the analog and verification box in CHC Kenya OND briefings.
- **SADC** (`sadc.geojson`, `sadc_countries.geojson`): the 16 member states (Angola, Botswana, Comoros, DR Congo, Eswatini, Lesotho, Madagascar, Malawi, Mauritius, Mozambique, Namibia, Seychelles, South Africa, Tanzania, Zambia, Zimbabwe) from Natural Earth 1:50m admin-0 countries (public domain), coverage-simplified at 0.01° (~1 km) so neighbours share borders, rounded to 4 decimals. South Africa's sub-Antarctic Prince Edward Islands are left out. National borders follow Natural Earth's de facto lines, coarser than geoBoundaries; use `resolve-region` for a single country's exact outline or its provinces and districts.
- **Southern Africa core and regional domains** (`southern_africa_core.geojson`, `southern_africa_regional.geojson`): the rectangles of Magadzire et al. (2026), *Climate Services* 44: 100756. The core domain covers Zimbabwe, southern Zambia and Malawi, central Mozambique and north-east South Africa and Botswana, where ENSO impacts are strongest; the regional domain is the wider analysis area.
- **East Africa** (`east_africa.geojson`): the Natural Earth 110m Eastern Africa subregion clipped at 15°S, a Greater Horn view without southern Madagascar, Mozambique, Malawi, Zambia, and Zimbabwe.
