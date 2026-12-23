# Report templates

Three kinds. The agent fills `{…}` from the facts sheet. Markdown here; the final render is HTML/PDF
through `report-dashboard` (weather-skills-plotting) with the page in the `html` part, which embeds the
images and their provenance.
Layout target: A4, text column + figure column (figure beside the paragraph that cites it).

## 1. `seasonal-monitor` (default; observed season to date + forecast)

```markdown
# {headline: main finding, < 15 words}

{Region} – Agroclimatic Seasonal Monitor · {issue_date: D Month YYYY} · Data to {data_through}

## Key Messages
- {rainfall to date: where below/above average, magnitude, period}
- {ground conditions: vegetation / crop water / pasture and water}
- {short-term forecast: next 1–2 weeks}
- {seasonal outlook and drivers (ENSO/IOD)}
- {implications for crops, livestock, water; what to monitor}

[Figure 1 beside the key messages when the region profile says so (East Africa style)]

## Context            <!-- only if the profile lists several concurrent seasons -->
{one paragraph: which rainy seasons are under way, where, their months}

## Rainfall conditions to date
{1–3 paragraphs: season-to-date % of average (Figure 1), last month / dekad totals and anomaly (Figure 2),
dry spells, comparison with previous issue}

## Start of season            <!-- in onset months -->
{where onset has occurred, early / late by N dekads (Figure N), where onset is still expected and when}

## Crop conditions            <!-- WRSI regions -->
{WRSI anomaly (Figure N) by crop zone, stage of the season (season progress %), risk statement}

## Vegetation, pasture and water
{NDVI anomaly (Figure N); soil moisture (Figure N); water points / reservoirs only from analyst notes or a fetched product}

## Hazards                    <!-- if any flood/heat/cyclone/frost signal -->
1. {one sentence per hazard, numbered, GWH style}

## Forecast
### Next two weeks
{CHIRPS-GEFS 15-day total and anomaly (Figures N, N+1); where heavy or below-average rain is expected}
### Coming months
{NMME / C3S / RCOF outlook (Figure N) with terciles and confidence; temperature outlook; RCOF caveat}

## Climate drivers
{ENSO phase, strength, probability and source; IOD/SIOD/MJO if relevant; typical regional impact}

## Implications
{2–4 sentences: what the combination of conditions and forecast means for crops, livestock, water; what to monitor}

---
**Figures**: placed after the paragraph that first cites them (Figure 1 right after the Key Messages), as
`![Figure N. {title with product, variable, period, base}](path)` and then a line `Source: {organisation(s)}`.
The title is a title, not a finding: the takeaway is in the text.

---
*Produced automatically on {run_date} with weather skills from {list of data sources}. Not an official
FEWS NET product.* {Add "Processing history for every figure is attached (provenance)." only when the render step attaches it.}
{Suggested citation line only when `report.producer` is set: *{producer}. {Region} Agroclimatic Seasonal Monitor, {issue_date}: {headline}.*}
```

## 2. `seasonal-outlook` (pre-season or start of season; assumptions-led)

Same header. Sections: Key Messages → State of the climate system (ENSO, IOD, SIOD, MJO; one figure) →
Numbered **assumptions** per season (SMFB style) → Observed conditions entering the season
(soil moisture, vegetation, reservoir context) → Seasonal forecast and implications (RCOF + NMME/C3S figures) →
Implications and recommended monitoring.

Assumption block:

```markdown
**Assumption {k} of {n}: {season name and months}, {area}**
{The season is likely to be {above-average | average | below-average}, {begin on time | early | late}
in {areas}. Basis: {driver + forecast systems}. {uncertainty clause}.}
```

## 3. `hazards-brief` (weekly)

```markdown
# {Region} weather hazards, {week start} – {week end}
**Overview:** {one sentence}
1. {hazard, place, evidence, outlook}
2. …
**Past week:** {rainfall totals and anomalies, Figure 1 (7-day), Figure 2 (30/90-day anomaly)}
**Next week:** {forecast, heavy rain / dry / heat}
```
