# Writing task: draft the report from the facts pack

Everything you may state comes from `facts.json` (from `fewsnet-report-facts`) and the figures it lists.
Read the pack with `fewsnet-report-facts --show facts.json` (overview) and `--show facts.json --block NAME`
(one block in full), not by opening the file.
You have no other data.

Read the facts pack: `report` (dates, countries, region), `seasons`, `figures` (what each shows, its file
and its source line), the per-layer statistics by country, admin-1 unit and zone in
`observations_and_forecasts`, `context` (ENSO, IOD), `notes_for_writer`, `gaps` and `analyst_notes`.
Look at each figure. Use a map to say *where* inside a country something happens only where the facts'
admin-1 or zone statistics agree.

## Form comes from the region profile

The profile's "Report shape" overrides the generic template: its sections, its length, its paragraph
order and how many numbers it uses. The facts pack decides **where** conditions are above or below
average and how strongly. Most of it should end up as place names and directions, not as numbers. A
report that lists a number for every county is wrong even if every number is right. Before you write,
choose the one or two figures per paragraph worth giving as numbers. After you write, count your words
(captions included) and the numbers in the text, and cut until both fit the profile.

Name at most four places in a row; group the rest by the name FEWS NET uses ("the northern pastoral
counties", "the Juba valley", a `zones` name from the facts). When two indicators disagree for the same
place (above-average season rainfall but a below-median WRSI), say in one clause why both can hold.

Exceptions are what a reader needs most: when a zone or admin unit goes against its country's pattern
(near or above average inside a dry country, or the reverse), say so ("below average across Uganda except
Karamoja"). Check every `zones` entry for this before you write. When a unit's mean lies inside the
near-normal band but a large area share is beyond it, write "much of" or "parts of", not "across".

Write each paragraph the way an agroclimatologist briefs a food-security analyst: the condition, where,
the likely cause (onset, distribution, a dry month), and what it means for crops, pasture or water.

## Rules that matter most

- **Every number** you write must be in the facts pack (as written, or rounded to a whole number).
  Do not compute new numbers (no differences between two facts, no averages of countries).
- **No field observations**: planting progress, livestock deaths or births, prices, migration, crop
  stages seen on the ground, market or water-point reports. Write them only if `analyst_notes` contains
  them. If `analyst_notes` is empty, the report stays with what satellites, gauges and models show.
- Areas with `valid_share` below the threshold in `notes_for_writer`, or with low seasonal totals
  (dry-season percent-of-average caveat), get no strong percent-of-average claims.
- When the pack has a short-term forecast, describe it from both its total and its anomaly: say where it
  is wet and whether that is above or below average, place by place, as the facts show.
- Mention ENSO / IOD only if the facts pack holds a statement for this issue; how much space it gets is
  the region profile's call.
- Explain a pattern ("because …") only with a cause the pack or the profile states. Otherwise give the
  two facts side by side, or say the cause is not clear from these data.
- Cite figures in order the first time: "(Figure 1)". Each figure gets a short title (product, variable,
  period, base: no finding) and its source line from `figures[].source_line`. Read each figure's `note`.
- Mention each item of `gaps` once, briefly, where it applies. The footer date is `report.run_date`.

## Output

1. The report as one HTML page, `report.html` (and `report.pdf` if asked): fill the `html` template and
   render it with `report-dashboard` (never its decision-brief template). Draft in markdown first if that
   is easier (title, date line, Key Messages, sections, figures as `![Figure N. title](<file>)` followed by
   `Source: ...`), then move the text into the template.
2. `trace.md`: one row per sentence that holds a number or a place-specific claim: the sentence
   (shortened) and the fact path(s) that support it (e.g.
   `observations_and_forecasts.season_anom_mm.countries.Malawi.mean`).

Then run `fewsnet-report-check --draft report.html --facts facts.json` (a `report.md` draft works too) (the region comes from the pack) and fix every
`untraceable_numbers` entry that is yours, and every shape warning.
