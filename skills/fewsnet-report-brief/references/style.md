# Style guide (FEWS NET Seasonal Monitor register)

Derived from 135 English Seasonal Monitors (2023–2026, ~155,000 words) of FEWS NET's public archive, plus a close
read of the 2026 issues. Counts in brackets come from that corpus.

## Voice and register

- Technical-neutral, third person, no "we". Agencies are named as sources ("According to the
  Normalized Difference Vegetation Index (NDVI), …", "NOAA's Climate Prediction Center gives …").

- Present perfect for the season so far ("rainfall deficits have persisted"), simple past for a
  closed period ("During {month}, rainfall occurred mainly in …"), future with hedges for
  forecasts ("is expected to", "is likely to").

- Sentences of about 24 words (median); keep most under 40 and none over 60.
- Paragraphs of 3–7 sentences, one topic each: where/how much → why → so what.
- Lead with the conclusion, then the evidence: "Below-average harvests are likely in {area}, where
  the season has had well below-average rainfall and long dry spells (Figure 1)." (pattern, not a quote)

## Vocabulary

| Use | Avoid |
| --- | --- |
| below-average / above-average (hyphenated as adjectives: 535 / 688); "below average" after a verb | "subnormal", "deficient" as an adjective |
| average to above-average (141), near-average | "normal-ish" |
| below-normal / above-normal for **forecast terciles** and temperature | mixing "normal" and "average" for the same quantity in one sentence |
| deficits (349), surpluses (rare: prefer "above-average rainfall") | "shortfall" more than once per report |
| erratic, uneven, poor temporal and spatial distribution | "bad rains" |
| onset, effective onset, delayed onset by N dekads, early onset | "late start" without a magnitude |
| dry spells (135), prolonged dry spells, consecutive dry days | |
| localized (266; US spelling throughout: favorable, localized, center) | localised, favourable |
| dekad (158), pentad; "the first dekad of October" or "dekad 1 of October" | "10-day period" after the first use |
| pasture and water availability, rangeland, browse | |
| crop water requirements, moisture stress, waterlogging, flash flooding | |
| key: "percent" in prose (397), "%" in figure titles and ranges ("10–25 percent below average" or "<55% of average") | |

Hedging scale (pick by forecast confidence): "is forecast" / "is expected" (most common: 464) →
"likely" (375) → "may" / "could" / "might" (low confidence) → an explicit note that a forecast at
seasonal lead times is uncertain (seasonal leads). Do not use "possibly" (1 use in the corpus).

Connectives in use: However (366), In contrast, Similarly, Consequently, As a result, Nevertheless.
Use "However" at most once per paragraph.

## Numbers and dates

- Ranges, not false precision: "deficits of 25 to 100 mm", "10–25 percent below average",
  "up to {N} mm above average in parts of {area}". A number is a fact's value rounded to a whole number
  (half up), or a range whose two ends are both fact values ("57 to 75 percent" when one unit has 57 and another 75).
  Do not round to 5 or 10: that makes a number the facts do not hold.
- Numbers are sparing. FEWS NET Seasonal Monitors are qualitative and led by place: East and West Africa issues
  carry about one percent figure per issue, Southern Africa about four. Say *where* and *which direction*
  ("below-average rainfall across central and western Kenya"), and keep numbers for the one or two points per
  paragraph that matter most. Never list numbers unit by unit.

- Place names: use the profile's spellings for countries (DRC, Eswatini) and the facts' spellings for admin units.

- Exact periods with both ends: "1 to 30 September 2026", "October 1 through November 25, 2026",
  "as of dekad {d} of {month} {year}". Use one date style in a report; the default is `D Month YYYY`.

- Preliminary data: a fact with `preliminary_from` (or a describe line ending "(preliminary data from …)") is
  preliminary from that date. Say so once, where its numbers first appear ("preliminary FLDAS data for
  November"), and in its figure caption; give its values as ranges or rounded, never as exact figures.
- Climatology base in figure titles and at the first anomaly in the text: "percent of 1991–2020 average".
- ENSO probabilities as given by the source, with the source: "a greater than 81 percent chance of …" (the source's number, written with "percent").
- Latitudes with one decimal and a hemisphere: "14.8°N"; offsets "0.2° north of its climatological position".

## Geography

- Countries in the region's fixed order (see the region profile), then admin-1 / admin-2 names,
  agro-ecological zones ("bimodal areas", "pastoral and agropastoral areas", "Sahelian zones",
  "Dry Corridor") and basins.

- Compass phrasing: "northeastern DRC", "the central and southern parts of the region", "pockets of",
  "localized areas of".

- Only name an admin unit when the facts sheet has a zonal statistic for it.

## Figures

- Number in order of first mention: Figure 1, 2, … (sub-panels 1a, 1b, 1c for one product at
  several periods).

- Title: `<Product> <variable> (<units or "% of average">) for <period>[, percent of <base> average]`.
  Example: "CHIRPS rainfall difference from average (mm) for 1 to 31 March 2026".

- No takeaway under the figure: the finding is in the text that cites it.

- For readers outside the field, add a legend sentence that names the colour ranges and the
  class bounds of the map's own legend (which colours are below and which above average).

- `Source:` one spelling per organisation: `UCSB Climate Hazards Center`, `USGS EROS`,
  `NOAA CPC`, `Copernicus Climate Change Service`, `SADC Climate Services Centre`, `ICPAC`,
  plus `figure produced with weather skills` when we drew it. Keep FEWS NET's own credit only when
  republishing a FEWS NET image.

- Text references: "(Figure 2)" at the end of the clause that uses it (650 such references in the corpus).

## Key Messages

- 3–6 items (bullets in most regions, short paragraphs in East Africa and Southern Africa).
- Each 1–3 sentences, self-contained (no figure references, no "as mentioned").
- Order: rainfall to date → ground conditions → forecast and drivers → implications or action.
- At least one number per item where the data allow; at most one hedge per sentence.
- The headline title restates the most important message in under 15 words.

## Sentence patterns (for few-shot prompting; written for this guide, not quoted)

> Pattern: "In the {dekad} dekad of {month}, the Intertropical Front (ITF) moved south along most of
> its length, a sign that the rains are ending across the Sahel."

> Pattern: "Through {date}, CHIRPS-GEFS forecasts average to above-average rainfall (up to {N}
> percent above average) over {areas}."

> Pattern: "{Month} is usually dry over most of {area}, so above-average rainfall relative
> to a low average is unlikely to bring a substantial improvement in moisture availability (Figure N)."
> **Note this pattern**: a percent anomaly over a dry-season climatology must be put in context.

> Caveat for RCOF products (Southern Africa), in your own words: the outlook is a consensus made
> for a regional audience over large zones and long periods, it says nothing about how rain falls
> within the season, and users who need local detail should ask their national weather service (NMHS).

## Things FEWS NET writes that we must not (without analyst notes)

"Field informants report …", "reports of livestock deaths", "preliminary assessments indicate maize
yield deficits of around 28%", "farmers decided not to plant", reservoir percentages from operators.
These are ground observations; only `analyst_notes` can supply them. In their place, say what the
indicator shows and add, where useful, "field reports are needed to confirm crop conditions".
