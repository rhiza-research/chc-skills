# Region profile: Southern Africa

FEWS NET path `southern-africa` (region id 542). Corpus: 13 issues (2023–2026; 62 since 2021).
Median 5 pages, ~2200 words (the longest prose of all regions), 2–7 figures.
Several issues are SADC **Agromet Update** bulletins prepared with the SADC Climate Services Centre
(the acknowledgement at the end names the SADC Climate Services Centre as a partner of the source bulletin; an automated report does not claim that partnership).
Country order: north → south (DRC, Angola, Tanzania, Zambia, Malawi, Mozambique, Madagascar, Namibia, Botswana, Zimbabwe, South Africa, Lesotho, Eswatini; island states last).

## Season

One main season, **October to May** (agricultural year "2026/2027"). Onset from September/October
(central DRC, northeastern Angola, eastern Madagascar) through November (east-central region) to
December (arid west, parts of northeastern Mozambique, central Tanzania, central Malawi, southwestern
Madagascar). Issues run monthly from October (pre-season) to about March/April.
Cyclone season: South-West Indian Ocean, November–April.

## Report shape (13 issues, 2023–2026)

- 1,550–3,450 words (median about 2,200). When the pack has no forecast, outlook or reservoir data, the report
  is shorter: do not pad. Key Messages are 4–7 paragraphs (not bullets), one per section topic.
- Sections in the order below. "Seasonal forecast and implications for agriculture" stays even without a
  forecast in the pack: there it says what the observed conditions mean for the start of the season. "State of
  ENSO" is kept whenever the pack has an ENSO statement. Leave out "Acknowledgement" unless the pack names a
  collaborating centre.
- Numbers: 0–16 values per issue (median 4; a value repeated from the Key Messages counts again), mostly mm ranges and anomalies ("deficits of {N} to {M} mm",
  "up to {N} mm above average in parts of {area}"), rarely percent.
- Exceptions inside a country (one province dry while the rest of the country is wet) get their own clause.

## Sections used (FEWS NET order)

Key Messages → Rainfall conditions to date → Vegetation, grazing, & livestock → Soil moisture,
water resources, & energy → Seasonal forecast and implications for agriculture → State of ENSO →
Acknowledgement.

Where the plan's figures go: season, peak-season and recent rainfall, onset (start of season) and WRSI under
"Rainfall conditions to date"; NDVI under "Vegetation"; soil moisture and land surface temperature under "Soil
moisture, water resources, & energy"; CHIRPS-GEFS, SubC and NMME under "Seasonal forecast"; ENSO last. Number
the figures in that order of first mention (the plan already does).

## Figure set and recipes

| Fig | Product | Published route | Data route |
| --- | --- | --- | --- |
| 0 | CHIRPS season to date (% of average) | Early Estimates `Seasonal_Rainfall/observed/africa_southern/oct_to_apr/pngs/POA_Current.png` (also `dec_to_feb`) | `early-estimate` (*branch*) |
| 1a | CHIRPS monthly total (mm) | Early Estimates `Recent_Rainfall/observed/moving_06pentad/africa_southern/pngs/Total_06PentAccum_Current.png` (6 pentads ≈ 1 month) | `chirps-fetch` → `aggregate-temporal` |
| 1b | CHIRPS difference from average (mm) | `…/Anomaly_06PentAccum_Current.png` | + `climatology` → `difference` |
| 1c | Preliminary CHIRPS for the latest dekad | `moving_02pentad/africa_southern/` | `chirps-fetch` (prelim) |
| 2 | Onset of rainfall anomaly (dekads) | CHC `WRSI/Latest/Southern_Africa/<Season>/<Crop>/CurrentSOSAnomaly.png` | `fews-net-fetch -v sos_anomaly --region southern` |
| 3 | NDVI % of average (dekad) | USGS WMS `evmod-eviirs-ndvi_africa_dekad_pctm` | `fews-net-fetch -v ndvi_pct_of_mean` |
| 4 | Soil moisture 0–100 cm % anomaly (month) | USGS WMS `soilmoisture-0-100cm_global_month_pctm` | *new* `usgs-fews-fetch` |
| 5a/5b | SARCOF consensus outlook (OND, JFM) | ❓ SADC CSC | *new* `rcof-outlook-fetch` |
| opt | WRSI (maize Oct–May `south-maize-octmay`) | CHC WRSI Latest | `fews-net-fetch --wrsi-season sa` |
| opt | Dry spells / heat days | – | `smoothed-dry-spell`, `heat-days` (*branch*) |
| opt | Botswana High / Angola Low | – | `circulation-index` (*branch*) |

## Standard paragraphs

- **SARCOF caveat** (only when analyst_notes give the SARCOF outlook; otherwise put the same caution on the NMME outlook: large zones, no within-season distribution, national weather services for local forecasts) (verbatim idea): consensus forecast for a regional audience, large zones and long time scales; no
  within-season distribution (dry spells, cyclones, intense rainfall); national forecasts from the NMHS.

- **ENSO paragraph**: phase and strength with CPC probability; the typical regional signal (El Niño: drier
  centre and south, wetter in parts of the west and northeast; La Niña broadly the reverse);
  heat and dry-spell implications.

- **Water and energy**: Kariba (ZRA, % usable storage and level in m), Cahora Bassa (HCB), Zimbabwe national storage (ZINWA),
  lakes Edward/Kivu/Albert. **Analyst notes only** (no automated source yet).

- **Implications**: anticipatory action and monitoring language.

## Recurring places

Maize triangle (South Africa), Kariba, Zambezi, Limpopo; southern Malawi; central and southern Mozambique; northeastern DRC; Cunene/Namibe (Angola).
