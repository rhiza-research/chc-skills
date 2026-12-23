# HTML page for the finished report (render with `report-dashboard`)

Deliver the report as one self-contained page: fill the template below and pass it to `report-dashboard`
(`uv run …/report_dashboard.py -o report.html [-o report.pdf] --html "$(cat <<'EOF' … EOF)"`), which embeds the
figures and their processing history. Then check that page: `fewsnet-report-check --draft report.html`.

- Use this template, **not** report-dashboard's `decision-brief.html`: a seasonal monitor has no "bottom line"
  verdicts, headline-number tiles, recommendations, evidence table or confidentiality tag, and its production
  note must not say more than the one below.
- Replace every `{…}`. Keep the section order of the region profile; drop a section the plan has no figure or
  fact for. One `<p>` per paragraph; one `<li>` per Key Message.
- Figures: one `<figure>` right after the paragraph that first cites it, numbered in that order. The caption
  is the figure's title (product, variable, period, base: no finding), then its source line from
  `figures[].source_line`. Add `class="side"` to put a figure beside its paragraph (place the figure before
  the paragraph then).
- Image paths are the plan's figure files (`figures/fig1.png`, …), relative to the plan's folder, and the
  call runs from that folder.
- No FEWS NET logo, byline, disclaimer or "FEWS NET" in the title: the page is not a FEWS NET product.

```html
<title>{Region} Agroclimatic Seasonal Monitor, {issue_date: D Month YYYY}</title>
<style>
  :root { --ink: #1f2326; --muted: #5f676e; --rule: #d9dde0; --accent: #7a4a1d; --tint: #f6f1ea;
          --serif: Charter, "Iowan Old Style", Georgia, serif; --sans: "Helvetica Neue", Arial, sans-serif; }
  @page { size: A4; margin: 15mm 15mm 17mm; }
  * { -webkit-print-color-adjust: exact; print-color-adjust: exact; box-sizing: border-box; }
  body { font: 10pt/1.5 var(--sans); color: var(--ink); counter-reset: fig; }
  @media screen { body { max-width: 210mm; margin: 0 auto; padding: 12mm 15mm; } }
  .kind { font: 700 8pt var(--sans); letter-spacing: .12em; text-transform: uppercase; color: var(--accent);
          border-bottom: 2.5pt solid var(--accent); padding-bottom: 4pt; margin: 0 0 12pt; }
  h1 { font: 600 21pt/1.15 var(--serif); color: var(--ink); margin: 0 0 5pt; padding: 0; border: 0; }
  .dateline { font-size: 9pt; color: var(--muted); margin: 0 0 14pt; }
  .dateline span + span::before { content: "\00b7"; margin: 0 6pt; color: #b3b9be; }
  .km { background: var(--tint); border-left: 3pt solid var(--accent); padding: 8pt 12pt 4pt; margin: 0 0 14pt; break-inside: avoid; }
  .km h2 { margin: 0 0 4pt; padding: 0; border: 0; font-size: 12pt; }
  .km ul { margin: 0; padding-left: 14pt; }
  .km li { margin: 0 0 6pt; }
  h2 { font: 600 13pt/1.25 var(--serif); color: var(--ink); margin: 18pt 0 6pt; padding: 5pt 0 0; border: 0; border-top: 1px solid var(--ink); break-after: avoid; }
  h3 { font: 600 10.5pt var(--sans); color: var(--ink); margin: 12pt 0 4pt; padding: 0; border: 0; break-after: avoid; }
  p { margin: 0 0 7pt; }
  figure { margin: 8pt 0 12pt; break-inside: avoid; }
  figure.side { float: right; width: 47%; margin: 2pt 0 8pt 12pt; }
  figure img { display: block; max-width: 100%; max-height: 110mm; margin: 0 auto 4pt; }
  figcaption { text-align: left; font-size: 8.5pt; color: var(--muted); border-top: 1px solid var(--rule); padding-top: 3pt; }
  figcaption b { color: var(--ink); }
  section { overflow: hidden; }
  .production { clear: both; font-size: 8pt; color: var(--muted); border-top: 1px solid var(--rule); margin-top: 18pt; padding-top: 5pt; }
</style>

<p class="kind">Agroclimatic seasonal monitor</p>
<h1>{headline: the main finding, under 15 words}</h1>
<p class="dateline"><span>{Region}</span> <span>{issue_date: D Month YYYY}</span> <span>Data to {data_through: D Month YYYY}</span></p>

<section class="km">
  <h2>Key Messages</h2>
  <ul>
    <li>{rainfall to date: where below or above average, how much, over what period (Figure 1)}</li>
    <li>{ground conditions: crop water, vegetation, soil moisture}</li>
    <li>{the next one to two weeks}</li>
    <li>{the seasonal outlook and ENSO}</li>
    <li>{what the combination means and what to monitor}</li>
  </ul>
</section>

<section>
  <h2>{Section title from the region profile, e.g. Rainfall conditions to date}</h2>
  <p>{paragraph citing (Figure 1)}</p>
  <figure><img src="figures/fig1.png" alt="{figure title}"><figcaption><b>Figure 1.</b> {title: product, variable, period, base}. Source: {source_line}</figcaption></figure>
  <p>{paragraph citing (Figure 2)}</p>
  <figure><img src="figures/fig2.png" alt="{figure title}"><figcaption><b>Figure 2.</b> {title}. Source: {source_line}</figcaption></figure>
</section>

<section>
  <h2>{next section}</h2>
  <figure class="side"><img src="figures/fig3.png" alt="{figure title}"><figcaption><b>Figure 3.</b> {title}. Source: {source_line}</figcaption></figure>
  <p>{paragraph citing (Figure 3), with the figure beside it}</p>
</section>

<!-- … one <section> per section of the region profile, ending with the ENSO / climate drivers section … -->

<p class="production">Produced automatically on {run_date} from {data sources, e.g. UCSB Climate Hazards Center (CHIRPS, CHIRPS-GEFS), USGS EROS (GeoWRSI, eVIIRS, FLDAS), NOAA CPC (NMME, ENSO)}. Each figure carries its processing history. Not an official FEWS NET product.</p>
```
