---
name: plot-precip-mjo-hovmoller
description: "Render a time-longitude (Hovmöller) PNG of tropical-wave-filter output that shows whether a filtered MJO is real. It puts the unfiltered 5S-5N rainfall anomaly, with MJO-filtered contours, beside the MJO band, the westward mirror band, net eastward variance against its IMERG normal and (optionally) the stricter tight band, and prints the filter's MJO-check values under the figure. Use when a briefing needs a precipitation MJO Hovmöller, or to judge whether filtered wet and dry spells are an MJO or rain that pulses in place."
license: MIT
compatibility: Requires Python 3.12 and uv.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/plot_precip_mjo_hovmoller.py *)
metadata:
  catalog-group: figure
---

# plot-precip-mjo-hovmoller

Draws one PNG from a `tropical-wave-filter` Zarr: IMERG above the "Begin forecast" line, the forecast below it, time running down.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/plot_precip_mjo_hovmoller.py -i MJO.zarr [--member mean|control|N] \
  [--panels raw|mjo|tight|west|net ...] [--smooth-days 5] [--weeks-before 12] [--weeks-after N] \
  [--highlight-lon 33/42] [--highlight-label Kenya] [--title TEXT] -o OUT.png
```

### Arguments
- `--input`, `-i` — `tropical-wave-filter` output for precipitation (`--field precip`, with the `mjo` wave).
- `--member` — `mean` (the ensemble mean), `control`, or a member number. Default: `mean`.
- `--panels` — repeat for several, drawn in the order given. Default: `raw`, `mjo`, `west` and `net`, those the input holds. The choices:
  - `raw`: the unfiltered anomaly, as a centred `--smooth-days` running mean, with MJO-band contours. Solid black means wet, dashed red means dry, at ±0.5, 1, 2, 3, 4 and 5 mm day-1.
  - `mjo`: the MJO band (eastward k 0-9, 20-100 days).
  - `tight`: the tight band (by default eastward k 1-5, 30-96 days).
  - `west`: the westward mirror of the MJO band (westward k 1-9, 20-100 days).
  - `net`: net eastward variance (the filter's `mjo_check_net_eastward_5s5n`, 31-day running: the tight band against its westward mirror in current output, k 1-9 in older output) minus its IMERG normal for the calendar day. Red = more eastward than normal, blue = less eastward or more westward, at ±0.5, 1, 2, 3 and 4 (mm day-1)². With `--member mean` it is the mean over members. MJO-band contours at ±1, 2 and 3 mm day-1 (solid wet, dashed dry). Grey marks the days where the running window is one-sided.

  `tight`, `west` and `net` need an input from a `tropical-wave-filter` version that writes them. Asked for explicitly with an older input, they exit 2.
- `--smooth-days` — running mean on the `raw` panel, in days. Default: `5`. `1` turns it off.
- `--weeks-before` — observed weeks shown. Default: `12`, capped at what the input holds (`--window-before` of the filter, 90 days by default).
- `--weeks-after` — forecast weeks shown. Default: the whole forecast.
- `--highlight-lon` — `W/E` longitudes boxed on every panel and summarised under the figure, or `none`. Default: `33/42` (Kenya).
- `--highlight-label` — text over the box. Default: `Kenya`.
- `--title` — figure title. Default: automatic.
- `--output`, `-o` — PNG path.

### Reading it
- **Compare the `raw` panel with the contours.** In an MJO the raw wet patches themselves run diagonally, eastward at about 4-8 m/s, which is 35-70° of longitude in 10 days. Vertical stripes in the raw field under diagonal contours mean rain that pulses in place. The filter turns those into moving bands.
- **`west` as strong as `mjo`** over a region: the signal there is mostly standing.
- **The `net` panel:** where a filtered wet or dry spell sits on red or white, the variance there is at least as eastward as normal. On blue it is weaker or more westward than normal. Blue does not mean westward by itself: over the Indian Ocean the normal is large, so blue can still be eastward. The near-zero normal over Africa and east of the date line makes the anomaly there the actual value.
- **A band that fades in `tight`:** it was mostly wavenumber 0 (the whole belt together) or 20-30 day power.
- **The line under the figure** gives the filter's MJO check for the boxed region and the Indian Ocean (60-90E): net eastward variance in (mm day-1)², propagating share, tight/MJO amplitude and k=0 share. Each is shown for the observed and forecast windows, with the IMERG climate value in brackets. Net eastward variance or tight/MJO well below the climate, or a k=0 share well above it, point away from an MJO.
- **Dry contours next to the strongest wet events** are partly the band-pass filter's response to the wet event, not suppressed rain. Check the raw panel under them.
- See `tropical-wave-filter`'s "Is it an MJO?" section for the other checks (RMM) and how to report the result.

### Notes
- All panels are 5S-5N means (cos-latitude weighted), the band the MJO check uses. Longitudes run 0 to 360, so Africa is on the left and the date line in the middle.
- Shading:
  - `raw`: brown to blue at ±1, 2, 4, 6 and 10 mm day-1.
  - filtered panels: the same colours at ±0.5, 1, 2, 3 and 4 mm day-1.
- The ensemble mean damps the forecast part, most of all at long leads. Use `--member control` or a member number to see a single realisation.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/plot_precip_mjo_hovmoller.py -i mjo_precip_ecmwf_2026-11-30.zarr --weeks-after 5 -o hov_mjo_check.png
```
This shows 12 weeks of IMERG and 5 forecast weeks of the ECMWF ensemble mean in four panels (raw, MJO, westward, net), with Kenya boxed and the MJO check underneath. Add `--panels tight` to the list for the tight band.
