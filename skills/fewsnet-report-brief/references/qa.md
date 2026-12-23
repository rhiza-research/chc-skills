# QA checklist (run before rendering)

The agent answers each item with pass/fail and fixes every fail. A second model can run this as a
reviewer with only the report, `facts.json` and the figures.

## Traceability

- [ ] Every number in the text appears in `facts.json` (same value or a range that contains it).
- [ ] Every place name in the text has a zonal fact or lies inside an area named in a fact's summary.
- [ ] Every forecast statement names the system and issue date (or initial-conditions month) in the text or the figure title.
- [ ] Field-condition statements (livestock, crops in the field, prices, displacement, reservoirs) appear only if `analyst_notes` contain them.
- [ ] Every item in `gaps` is mentioned in the report.

## Figures

- [ ] Figures numbered 1..N in order of first mention; each referenced at least once as "(Figure N)".
- [ ] Each figure has a title with product, variable, period (and base for anomalies) and a `Source:` line.
- [ ] The text's reading of each figure agrees with the figure (spot check: the 2 most-cited areas per figure, against the zonal facts).
- [ ] Periods are consistent: season-to-date figures end on `data_through`; forecast figures start on or after the issue date.
- [ ] Published figures are the latest available on the run date (pipeline check on the archive timestamp, before the writer; the writer only reports a figure `note` that says otherwise).

## Style

- [ ] Headline < 15 words, states a finding.
- [ ] 3–6 Key Messages, no figure references; numbers only where the region profile's style uses them.
- [ ] US spelling; hyphenated "below-average/above-average" before nouns; "percent" in prose.
- [ ] No sentence over 60 words; median about 20–28.
- [ ] Forecast language hedged by confidence; no certainty for seasonal forecasts.
- [ ] Climatology base named at first anomaly.
- [ ] A dry-season caveat wherever a % anomaly is quoted for a month whose climatological rain is very low.

## Identity and attribution

- [ ] Footer states automatic production, data sources and run date; no FEWS NET logo, byline or disclaimer copied.
- [ ] Each republished third-party image keeps its producer's credit.
- [ ] Provenance (weather_skills_history) is attached for every figure we made (render step; not the writer's job).
