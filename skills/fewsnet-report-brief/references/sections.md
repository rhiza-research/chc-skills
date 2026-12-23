# Section prompts

One prompt per section. Each lists the **facts it needs** (keys in the facts sheet, see
`04_facts_sheet_spec.md`), what to write, and a pattern sentence. Give the section writer only its
facts, the style guide and the region profile.

---

## S1. Headline title

**Needs:** the 3 highest-ranked facts (largest area or magnitude anomaly, any hazard, the forecast direction).
**Write:** one clause, < 15 words, stating the main finding and where. No date, no region prefix unless it is the subject.
**Patterns:** "{Condition} {persists | emerges | eases} across {area}"; "{Season} draws to an end with {deficits | surpluses} in {places}";
"{Activity} underway despite {condition}"; "{Erratic | Delayed | Early} start of the {season} across {area}".

## S2. Key Messages

**Needs:** the summary sentence of each body section.
**Write:** 3–6 items in the order of the template, each 1–3 sentences, no figure references; numbers only as the region profile allows (East Africa: none).
Write them **after** the body, by compressing each section's first sentence (and its strongest number, where the profile uses numbers).

## S3. Context (multi-season regions)

**Needs:** `active_seasons` from the region profile / season-context: name, months, countries/areas.
**Write:** "Context: Between {month} and {month}, the following rainy seasons are under way in parts of {region}: {season} ({months}) in {areas}; …"
Use the local season names (Deyr, Gu, Hageya, Kiremt, Belg, short rains, long rains, Season A/B, Primera/Postrera, Segunda).

## S4. Rainfall conditions to date

**Needs:** `rain.season_to_date` (period, POA classes by country/admin-1, area fraction < 75 % / > 125 %), `rain.last_period`
(total, anomaly mm), `dry_spells` (max length, where), previous issue's numbers (`rain.previous`).
**Write:**

1. Season-to-date statement with period and base (Figure 1): where below / near / above average, magnitudes as ranges.
2. Recent period (last month or dekads): where rain fell, totals, anomaly (Figure 2); out-of-season rain flagged as such.
3. Trend: improved / deteriorated compared with the previous issue; dry spells.
**Pattern:** "Cumulative rainfall since the start of the {season} ({start} to {end}) has been {variable | below average | above average}
across {area}, with {deficits of X–Y percent | X–Y mm} in {places} (Figure 1). In contrast, {places} received {…}."

## S5. Start of season

**Needs:** `onset` (fraction of cropped area with onset, dekads early/late by area, areas yet to start, typical onset dekad).
**Write:** where an effective onset has occurred; early / late by how many dekads; where onset is still expected and when typically;
the CHIRPS-GEFS / 30-day outlook for areas still waiting.
**Pattern:** "As of {dekad N of Month YYYY}, {an effective onset had occurred | onset had not yet occurred} in {areas}, {N dekads early | up to N dekads late}
compared with average (Figure N). Across {areas}, onset typically occurs in {month}."

## S6. Crop conditions (WRSI)

**Needs:** `wrsi` (run, crop, season progress %, anomaly classes by admin-1, area fraction < 90 % / < 50 %).
**Write:** crop water requirement status by zone; what the WRSI outlook (current + average rain to season end) implies; season stage.
**Rule:** WRSI < 50 means likely crop failure; 50–80 poor to mediocre; 80–100 average to very good; anomaly 90–110 % is near average.
Do not state yields or production unless analyst notes give them.

## S7. Vegetation, pasture and water

**Needs:** `ndvi` (anomaly or % of mean by admin-1, change since previous dekad), `soil_moisture` (% anomaly), optional `water_points`, `reservoirs` (analyst notes).
**Write:** vegetation condition and its cause (recent rain, previous season), pastoral implications phrased as indicator statements,
soil moisture pattern, flood risk where soils are saturated.
**Pattern:** "According to the NDVI, vegetation conditions are {below average | average | above average} in {areas} (Figure N), mainly due to {…}."

## S8. Hazards

**Needs:** `hazards[]` (type, area, evidence, outlook window).
**Write:** numbered list, one sentence each, GWH style: "{N}) {Hazard} {is likely | persists} in {area} {because/after} {evidence}."

## S9. Forecast: next two weeks

**Needs:** `forecast.short` (CHIRPS-GEFS 15-day total and anomaly by area, issue date, valid period; heavy-rain cells > 50 / 100 mm).
**Write:** where rain is forecast, amounts, anomaly, and implications (planting, flooding, dryness). Name the issue date.
**Pattern:** "The CHIRPS-GEFS forecast issued {date} indicates {amounts} across {areas} from {start} to {end} (Figure N),
{above | below} average in {areas} (Figure N+1)."

## S10. Forecast: coming months

**Needs:** `forecast.seasonal` (system, issue month, target months, tercile probabilities by area, temperature), `rcof` (name, issue, map, statement).
**Write:** tercile tilt by area with confidence (if the figure is an ensemble-mean anomaly map instead, the direction of the anomaly by area, no numbers); temperature outlook; implications; RCOF caveat when an RCOF map is shown;
a dry-season caveat when the climatological rain is near zero.
**Pattern:** "{System} forecasts for {months} indicate increased chances of {above | below}-average rainfall over {areas} (Figure N),
{with probabilities of up to X percent}."

## S11. Climate drivers

**Needs:** `enso` (phase, strength, probabilities with source and date, expected peak/decay), `iod`, `siod`, `mjo` (if relevant to the next 2–4 weeks),
`enso_impacts` from the region profile.
**Write:** state, outlook, typical impact for this region and season, one sentence on how the current event compares with history if analog data exist.

## S12. Implications

**Needs:** the summary of every section.
**Write:** 2–4 sentences combining conditions and forecast into risks for crops, livestock and water; what to monitor next; no policy prescriptions
beyond "monitoring and anticipatory action" language.
