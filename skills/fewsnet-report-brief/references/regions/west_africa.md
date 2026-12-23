# Region profile: West Africa

FEWS NET path `west-africa` (region id 519). Corpus: 24 issues; median 3 pages, ~770 words, 3 figures.
Issues roughly monthly from May/June to October; short and figure-led.
Geography order: Sahel west → east (Mauritania, Senegal, Mali, Burkina Faso, Niger, northeastern Nigeria, Chad),
then Sudano-Guinean zones and the bimodal Gulf of Guinea countries (Côte d'Ivoire, Ghana, Togo, Benin, southern Nigeria, Cameroon), CAR.

## Seasons

- Unimodal Sahel and Sudanian zones: **June–September** main season (sowing May–July; harvest Sep–Nov). The Intertropical Front (ITF) position tracks the season.
- Bimodal Gulf of Guinea: first season **April–July**, second season **September–November**.
- Dry season December–April (Harmattan).

## Sections used

Key Messages → Update on Seasonal Progress → Forecasts → Seasonal Calendar in a Typical Year (figure).

## Figure set and recipes

| Fig | Product | Published route | Data route |
| --- | --- | --- | --- |
| 1 | ITF position and RFE accumulated precipitation (dekad) | CPC ITF via `africa-itf` | `rfe-fetch` + ITF latitudes |
| 2 | CHIRPS season total anomaly (% of average) from 1 May | Early Estimates `Seasonal_Rainfall/observed/africa_west/may_to_oct/pngs/POA_Current.png` (also `jun_to_oct`, `jul_to_oct`, bimodal `apr_to_jul`, `sep_to_nov`) | `chirps-fetch` → `early-estimate` |
| 3 | Combined CHIRPS anomaly + consecutive dry days (30 days) | – | `chirps-fetch` → `spell-length` (*branch*) → `plot` |
| 4 | WRSI anomaly (millet, May–Nov `west-millet-maynov`; rangeland `west1`) | CHC `WRSI/Latest/West_Africa/…` | `fews-net-fetch --region west --wrsi-season wa` |
| opt | Monthly forecasts NMME, C3S, WMO LC | CHC `NMME/Latest/W_Africa/` | *new* `nmme-fetch`, *new* `c3s-seasonal-fetch` |
| opt | PRESASS outlook | ❓ AGRHYMET/ACMAD | *new* `rcof-outlook-fetch` |

## Standard content

- ITF paragraph: dekad, western and eastern sector latitudes (to 0.1°N), offset from climatology and from the previous dekad, and what it implies (advance → season progressing; southward retreat → end of season).
- Season-to-date anomaly from 1 May; dry spells > 10–11 consecutive days; WRSI classes (<50, 51–70, 71–90 % of average).
- Pastoral conditions in the Sahel (pasture deficits, water points, early lean season) are field-informed: analyst notes only.
