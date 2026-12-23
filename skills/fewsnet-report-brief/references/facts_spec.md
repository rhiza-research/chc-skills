# Facts sheet (`facts.json`)

The one file between the data and the prose. The writer may only use what is here. Each fact
points at the figure and the skill output it came from, so the QA step can trace every number.

```yaml
report:
  kind: seasonal-monitor            # seasonal-monitor | seasonal-outlook | hazards-brief
  region: East Africa               # region profile (fewsnet-report-brief --region)
  countries: [Kenya, Uganda, Rwanda, Burundi, South Sudan, Djibouti, Somalia, Ethiopia]
  issue_date: 2026-12-14
  last_obs_date: 2026-12-05         # last day of observed rainfall used
  run_date: 2026-12-14T08:00Z
  previous_issue: facts.json of the last issue (optional)

plan:
  active_seasons:
    - {name: "Short rains", months: OND, areas: ["Kenya (north, northeast, south, coast)"]}
    - {name: Deyr, months: OND, areas: [Somalia]}
  season_start: 2026-10-01
  figures:
    - id: F1
      product: CHIRPS v3 (final + prelim)
      variable: season-to-date rainfall, percent of 1991-2020 average
      period: [2026-10-01, 2026-12-05]
      route: published                # published | computed
      source_url: https://data.chc.ucsb.edu/products/Early_Estimates/v3/Seasonal_Rainfall/observed/africa_east/oct_to_dec/pngs/POA_Current.png
      file: figs/F1_poa.png
      data: data/chirps_poa_oct_dec.zarr      # for zonal stats, even when the image is published
      source_line: UCSB Climate Hazards Center
      status: ok                      # ok | late | missing

facts:
  rain.season_to_date:
    figure: F1
    by_country:                       # from a zonal summary of data/chirps_poa_oct_dec.zarr
      Kenya: {mean_pct: 62, area_lt75: 0.71, area_gt125: 0.06, worst_admin1: [Wajir, Isiolo, Marsabit]}
      Somalia: {mean_pct: 128, area_lt75: 0.05, area_gt125: 0.44, best_admin1: [Hiraan, Galgaduud]}
    summary: "{one line: where below and where above average}"
  rain.last_period: {figure: F2, period: [2026-11-01, 2026-11-30], ...}
  dry_spells: {figure: null, max_cdd_days: 18, where: [...]}
  onset: {figure: F3, run: eastt-maize-octfeb, onset_fraction: 0.82, late_by_dekads: {Kenya south-west: "1-2"}}
  wrsi: {figure: F4, run: eastt-maize-octfeb, season_progress_pct: 67, area_lt90: {...}}
  ndvi: {figure: F5, dekad: 2026-11-26/2026-12-05, by_country: {...}}
  soil_moisture: {figure: null, month: 2026-11, prelim: true, by_country: {...}}
  forecast.short: {figure: [F6, F7], system: CHIRPS-GEFS v3, issued: 2026-12-14, valid: [2026-12-14, 2026-12-28], heavy_rain_gt100mm: [...]}
  forecast.seasonal: {figure: F8, system: NMME, issued: 2026-12, target: 2027-01, tercile: {above: [...], below: [...]}}
  enso: {phase: "El Niño", strength: "very strong", source: "NOAA CPC ENSO diagnostic discussion", issued: 2026-12-11,
         probability_text: "...", peak: OND 2026, decay: "neutral by MJJ 2027"}
  hazards: [{type: flooding, area: "...", evidence: "...", window: "next week"}]

analyst_notes:                       # optional, human-written; the only source of field statements
  - "Livestock deaths reported in Baringo and Turkana (county drought bulletins, Dec 2026)."

gaps:                                # inputs that were missing or late; the report must mention them
  - "eVIIRS NDVI for dekad 2026-12-06/15 not yet published."
```

## How the numbers are produced (skills)

| Fact | Recipe (existing skills unless marked *new*) |
| --- | --- |
| Zonal % of average per country / admin-1 | `label-group` (admin units) → `summarize-dim` (mean, by label); area fraction below a threshold: `indicator` → `summarize-dim`. A *new* `region-facts` skill would do this in one call and emit the YAML block directly. |
| Comparison with previous issue | read previous `facts.json` |
| Onset, WRSI, NDVI per admin-1 | `fews-net-fetch` (*branch*) → `label-group` → `summarize-dim` |
| Dry spells | `spell-length` (*branch*) or `smoothed-dry-spell` (*branch*) |
| Heavy-rain areas in the forecast | `chirps-gefs-fetch` (*branch*) → `indicator` (> 50 / 100 mm) → `label-group` |
| ENSO state | `iod-enso-fetch` (BoM) + *new* `cpc-enso-status-fetch` (CPC text and probabilities); class via `enso-classify` (*branch*) |
