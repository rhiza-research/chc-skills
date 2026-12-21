---
name: plot-precip-mjo-maps
description: "Render weekly-mean maps of tropical-wave-filter output with the eastward MJO-band rainfall above its westward mirror (and optionally the unfiltered anomaly), one column per observed or forecast week, with each week's net eastward variance against its IMERG normal. Use when a briefing needs weekly MJO rainfall maps, or to see whether a filtered MJO signal is real: similar east and west maps mean rain pulsing in place, not an MJO."
license: MIT
compatibility: Requires Python 3.12 and uv. Coastlines come from Natural Earth (cartopy downloads them once); --no-coastlines needs no network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/plot_precip_mjo_maps.py *)
metadata:
  catalog-group: figure
---

# plot-precip-mjo-maps

Draws one PNG from a `tropical-wave-filter` Zarr. Each column is a week and each row a field: the eastward MJO band and its westward mirror, and optionally the unfiltered anomaly.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/plot_precip_mjo_maps.py -i MJO.zarr [--member mean|control|N] \
  [--rows raw|mjo|tight|west ...] [--weeks 4] [--weeks-before 0] [--bbox 15/20/-15/80] \
  [--highlight-box 5/34/-4.7/42] [--no-coastlines] [--title TEXT] -o OUT.png
```

### Arguments
- `--input`, `-i` — `tropical-wave-filter` output for precipitation (`--field precip`, with the `mjo` wave), holding `precip_mjo_westward`.
  - Outputs from before that field existed draw only `--rows mjo` and `--rows raw`. The `west` row exits 2 for them.
- `--member` — `mean` (the ensemble mean), `control`, or a member number. Default: `mean`.
- `--rows` — repeat for several. Default: `mjo` and `west`.
  - `raw`: the unfiltered weekly-mean anomaly.
  - `mjo`: the eastward MJO band (k 0-9, 20-100 days).
  - `tight`: the tight band (`precip_mjo_tight`, from `tropical-wave-filter --waves mjo_tight`; default eastward k 1-5, 30-96 days). An input with only the tight band draws this row by default.
  - `west`: its westward mirror (k 1-9, 20-100 days).
- `--weeks` — forecast weeks, starting on the first forecast day. Default: `4`, capped at the forecast's whole weeks.
- `--weeks-before` — observed IMERG weeks shown before them. Default: `0`.
  - It can be at most the input's whole observed weeks: `tropical-wave-filter --window-before`, 90 days (12 weeks) by default.
  - Observed weeks are where the check means most, because the forecast part depends on the model.
- `--bbox` — map area `N/W/S/E`. Default: `15/20/-15/80` (East Africa and the western Indian Ocean).
  - The map holds the input's latitudes: 15S-15N by default, up to 30S-30N when `tropical-wave-filter` ran with a larger `--lat-max`.
  - A box across 0E (e.g. `15/-20/-15/40`) or the date line works.
- `--highlight-box` — `N/W/S/E` box drawn on every map, or `none`. Default: `5/34/-4.7/42` (Kenya).
- `--no-coastlines` — plain longitude/latitude axes, with no Natural Earth download.
- `--title` — figure title. Default: automatic.
- `--output`, `-o` — PNG path.

### Reading it
- **Compare the east and west maps week by week.** In an MJO the eastward maps are clearly stronger near the equator and their wet area moves east from week to week.
- **Similar wet and dry areas in both rows at the same time** mean the rain pulses in place. Its eastward half is not an MJO.
- **Westward bands 5-15° off the equator**, often tilted, are more likely equatorial Rossby waves. They are a real westward-moving signal of their own, not the mirror of the MJO.
- **The numbers under each column** are that week's net eastward variance over the map's longitudes, in (mm day-1)², with its IMERG normal in brackets.
  - It is the filter's own check (`mjo_check_net_eastward_daily_5s5n`): the 5S-5N mean square of the tight band (eastward k 1-5, 30-96 days by default) minus that of its westward mirror, averaged over the week. It is not computed from the two map rows, which show the full MJO band (k 1-9, 20-100 days) and its mirror. Older filter output without that variable falls back to eastward k 1-9 minus westward k 1-9. With `--member mean` it is the mean over members, not the value of the ensemble-mean maps.
  - Near 0 means weak or standing rain; below 0 means westward.
  - It turns red when below the normal (31-day running, for the calendar day), or below 0 for an input without the normal.
  - One week over one region is noisy, so look at the run of weeks, not one value.
- The note under the figure also gives the filter's own check over the map's longitudes for the observed and forecast windows, with the IMERG climate.
- See `tropical-wave-filter`'s "Is it an MJO?" section for the other checks and how to report the result.

### Notes
- Weeks are 7-day means from the first forecast day, or the same 7-day steps back into the observations.
- Colour scales:
  - filtered rows: ±0.5, 1, 2, 3 and 4 mm day-1;
  - unfiltered row: ±1, 2, 4, 6 and 10 mm day-1.
- The ensemble mean damps the forecast part, most of all at long leads. Use `--member control` or a member number to see a single realisation.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/plot_precip_mjo_maps.py -i mjo_precip_ecmwf_2026-11-30.zarr --weeks-before 4 --rows raw --rows mjo --rows west -o maps_east_west.png
```
This shows four observed and four forecast weeks of the ECMWF ensemble mean over 20-80E, in three rows: unfiltered, eastward and westward. Kenya is boxed.
