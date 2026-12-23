# Region profile: East Africa

FEWS NET path `east-africa` (region id 531; Somalia 537 had its own monitor until mid-2024).
Corpus: 31 regional + 11 Somalia issues (2023–2026); median 5 pages, 5 figures, ~1500 words.
Country order: Kenya → Uganda → Rwanda / Burundi → South Sudan → Djibouti → Somalia → Ethiopia → Sudan → Tanzania (when relevant).

## Seasons (Context paragraph, as FEWS NET words them)

| Season window | Names and areas |
| --- | --- |
| March–May (MAM) | Gu (Somalia, Apr–Jun); long rains (Kenya, bimodal; western Kenya to Nov); first season (bimodal Uganda, SW Ethiopia, SW South Sudan); Season B (Burundi, mid-Feb–May); Belg (Ethiopia, mid-Feb–May); Diraac/Sugum (northern pastoral Ethiopia); Gu/Genna (southern and southeastern pastoral Ethiopia) |
| June–September (JJAS) | Kiremt (western, central, northern, eastern Ethiopia); main season (unimodal South Sudan and Sudan); long rains in unimodal Uganda (Karamoja, Mar–Sep) and Kenya (North Rift); Karan/Karma (Jul–Sep; northern pastoral Ethiopia, Sitti and Fafan, northern Somalia, Djibouti); second rains (Jul–Nov, bimodal South Sudan) |
| October–December (OND) | Short rains (northern, northeastern, southern and coastal Kenya); Season A (Burundi, Rwanda; Sep–Dec); second season (Uganda); Deyr (Somalia); Deyr/Hageya (southern and southeastern Ethiopia); Xays/Daada (coastal Djibouti, Oct–Feb) |

## Report shape (2026 issues: April, May, November, December)

- 1,300–1,600 words in all, captions included. Six figures.
- `## Key Messages`: 4–5 short paragraphs (not bullets), about 300 words together, almost no numbers:
  rainfall to date by area → crops → pasture and water → forecast and what it means.
- One `##` section per season in progress, titled by its months ("October – December Season"). There is no
  separate Context, Forecast, Climate drivers or Implications section. Inside it, paragraphs in this order:
  1. `Context:` (bold lead-in) the seasons under way, where, their months (from `seasons.in_progress`).
  2. Rainfall to date (Figure 1), country by country in the profile's country order, by direction and area.
  3. Crops (Figure 2): which countries and areas look favorable or poor, and why (onset, distribution, recent rain).
  4. Pasture and water (Figure 3): pastoral areas by country.
  5. Forecast (Figures 4–6) and its implications for late crops, pasture, water and flood risk, in one or two
     paragraphs. ENSO / IOD only as one clause here, if at all.
- Numbers: about one to five *values* (a percent, an amount in mm) in the whole text; dates, years,
  climatology bases and figure numbers do not count (a seasonal percent range, a forecast amount). The rest is
  direction and place: "below-average rainfall has persisted across central, northern and eastern Kenya".
- Every paragraph says what the condition means for crops, pasture or water, hedged ("might limit",
  "is likely to support").
- When a season is ending (December, June), add a sentence on whether the forecast rain can still make up
  the deficits.

## Figure set (in order) and recipes

| Fig | Product | Published route | Data route |
| --- | --- | --- | --- |
| 1 | CHIRPS season-to-date % of 1991–2020 average | CHC Early Estimates `Seasonal_Rainfall/observed/africa_east/<oct_to_dec\|mar_to_sep\|jun_to_sep>/pngs/POA_Current.png` | `chirps-fetch` → `early-estimate` (*branch*) |
| 2 | WRSI anomaly (short rains maize `eastt`, long rains maize `easte`, rangeland `east1/east2`, belg `eastk`) | CHC `WRSI/Latest/East_Africa/<Season>/<Crop>/WRSI_Outlook_Anomaly.png` | `fews-net-fetch --region east --wrsi-season et` (*branch*) |
| 3 | eVIIRS NDVI anomaly (dekad) | USGS WMS `evmod-eviirs-ndvi_africa_dekad_anom` | `fews-net-fetch -v ndvi_anomaly --region east` |
| 4–5 | CHIRPS-GEFS 15-day total and anomaly | CHC `CHIRPS-GEFS/v3/15_day/latest_pngs/c3g_{total,anom}_africa_east.png` | `chirps-gefs-fetch` (*branch*) → `plot` |
| 6 | NMME monthly / 3-month rainfall probability | CHC `NMME/Latest/E_Africa/plot_E_Africa_3month_prec_pctl_tercile_events_forecast_probability_IC_month.png` | *new* `nmme-fetch` |
| opt | IRI SubX weeks 3–4, ECMWF weekly | ❓ | `ecmwf-fetch`, `subc-mme-fetch` |
| opt | Water Point Monitor | ❓ USGS | *new* `water-point-fetch` |
| opt | GHACOF consensus outlook | ❓ ICPAC | *new* `rcof-outlook-fetch` |

## Drivers and their typical OND/MAM signals

- El Niño and positive IOD: wetter OND over the eastern Horn (Somalia, eastern Kenya, southern Ethiopia); La Niña / negative IOD: drier OND.
- MAM has weaker ENSO links; the corpus repeatedly says "past outcomes during El Niño are mostly insignificant" for MAM.
- January–February are dry months across much of the Horn: a % anomaly there needs the dry-season caveat.

## Recurring places

Kenya: ASAL counties (Turkana, Marsabit, Samburu, Isiolo, Wajir, Garissa, Mandera, Tana River), North Rift (Trans Nzoia, Uasin Gishu, Nakuru), western (Bungoma, Kakamega), southeastern marginal agricultural areas.
Uganda: Karamoja; central and southwestern bimodal (Masaka, Mbarara, Bushenyi).
Somalia: Bay, Bakool, Gedo, Hiraan (Hiiraan), Middle and Lower Shabelle (Shebelle in geoBoundaries; use the facts' spelling), Juba valley, Galgaduud, Mudug, Bari, Sanaag.
Ethiopia: Somali Region (Dolo Odo, Dolo Bay, Bare), Oromia, Tigray, Amhara, Afar.
South Sudan: Jonglei, Upper Nile, Unity, Equatorias, Greater Kapoeta, Sudd wetlands. Sudan: Sennar, Al Gazirah, Blue Nile, Darfur, Kordofan.
