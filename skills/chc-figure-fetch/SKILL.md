---
name: chc-figure-fetch
description: "Download a figure the Climate Hazards Center (UCSB) publishes, as the PNG it serves: Early Estimates seasonal rainfall maps (total, anomaly, percent of average, SPI, rank; observed or with the CHIRPS-GEFS forecast; latest or a past pentad from the archive), recent-rainfall maps over 1-18 pentads, CHIRPS-GEFS 15-day forecast total and anomaly, WRSI crop-season outlooks, CHC NMME outlooks, SubC multi-model 7/15/30-day outlooks (raw and bias-corrected weekly issues), and the CHC heat monitor (observed and 15-day forecast Tmax / heat index, global). Use when a report or briefing needs the CHC map itself rather than a redrawn one; for the data behind a map use chirps-fetch, chirps-gefs-fetch or the GeoTIFF URL it prints."
license: MIT
compatibility: Requires Python 3.12 and uv. Reads https://data.chc.ucsb.edu (public, no credentials).
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py *)
metadata:
  catalog-group: fetchers
---

# chc-figure-fetch

Finds a figure in the CHC data server folders and writes the PNG bytes as published (plus provenance).

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --product early-estimate --region africa_east --season oct_to_dec --stat Anomaly [--mode observed|with_forecast] [--date YYYY-MM-DD] -o fig.png
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --product early-estimate-recent --region africa_southern --window 6 --stat Total [--date YYYY-MM-DD] -o fig.png
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --product chirps-gefs --region africa_east --stat anom -o fig.png
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --product wrsi --region East_Africa --season OctFeb_ShortRains --crop Maize --stat WRSI_Outlook_Anomaly -o fig.png
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --product nmme --region E_Africa --variable prec_pctl_tercile -o fig.png
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --product subc --region southern_africa --window 30 [--variable pr] [--stat mme|anom|ecmwf_mme|weekly_mme|weekly_anom] [--date YYYY-MM-DD] -o fig.png
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --product subc-bc --region SA [--stat total|anomaly|pct_normal] [--date YYYY-MM-DD] -o fig.png
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --product heat-monitor [--stat GlobalHeat|AgriHeat|GlobalHeatIndex] [--window 1|3|6] [--mode with_forecast --variable T50dry|T80dry] [--date YYYY-MM-DD] -o fig.png
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --product early-estimate --region africa_east --season oct_to_dec --list
```

### Arguments
- `--product` — `early-estimate` (season to date), `early-estimate-recent` (last 1, 2, 6, 12 or 18 pentads), `chirps-gefs` (15-day forecast), `wrsi`, `nmme`, `subc` (SubC multi-model outlook, raw), `subc-bc` (bias-corrected SubC 30-day rainfall, issued weekly on Thursdays), `heat-monitor` (global maps only).
- `--region` — the CHC folder name; it differs by product (`africa_east` for Early Estimates and CHIRPS-GEFS, `East_Africa` for WRSI, `E_Africa` for NMME, `east_africa` for SubC, `EA` / `SA` / `WA` for subc-bc). heat-monitor takes none. `--list` shows what a folder holds.
- `--season` — Early Estimates `oct_to_dec`, `mar_to_sep`, `may_to_oct`, …; WRSI `OctFeb_ShortRains`, ….
- `--crop` — WRSI only, as CHC names the folder (`Maize`, `Rangeland`, …).
- `--stat` — Early Estimates `Total`, `Anomaly`, `POA`, `SPI`, `Rank`, `SPPP`; CHIRPS-GEFS `total` or `anom`; WRSI the layer (`WRSI_Outlook_Anomaly`, `LikelySOSAnomaly`, …); subc `mme` (default, the multi-model mean), `anom`, `ecmwf_mme`, `weekly_mme`, `weekly_anom` (weekly: `--window 7` only); subc-bc `total`, `anomaly` (default), `pct_normal`; heat-monitor `GlobalHeat` (default, Tmax), `AgriHeat` (Tmax over cropland), `GlobalHeatIndex`.
- `--mode` — Early Estimates: `observed` (CHIRPS only, default) or `with_forecast` (continued by the 3 pentads of CHIRPS-GEFS; a recent window of 18 pentads is then a 21-pentad map, and there is no 1-pentad one). heat-monitor: `with_forecast` gives the 15-day forecast.
- `--window` — `early-estimate-recent`: observed pentads; `subc`: 7, 15 or 30 days; heat-monitor: 1, 3 or 6 pentads (default 1).
- `--variable` — NMME layer, e.g. `prec_pctl_tercile`; subc variable `pr` (default), `tas`, `tasmax`, `tasmin`, `tdps`, `ts`; heat-monitor forecast threshold `T50dry` (default) or `T80dry`.
- `--date` — a past issue: Early Estimates take the pentad holding that day from the archive; CHIRPS-GEFS the forecast issued that day, which CHC archives only for some days. subc, subc-bc and heat-monitor take the newest issue on or before the day. WRSI and NMME have no dated archive and refuse it. Default: the latest figure.
- `--max-age` — fail when the latest figure is older than N days (some "Latest" folders stop updating).
- `--list` — print the files (name, date) in the folder the other flags point to, then exit.
- `-o`, `--output` — output PNG.

### Output
The PNG. Printed: `source:` URL, `last modified:`, and `period:` (Early Estimates: the pentads covered). For Seasonal_Rainfall maps it also prints the matching GeoTIFF URL, which `region-facts --tif` reads.

### Notes
- A past CHIRPS-GEFS forecast that is not archived as PNG fails with a DataError: fetch the data with `chirps-gefs-fetch --product 15day --date …` and draw it with `chc-style-map`.
- Archived Early Estimates are reprocessed (preliminary → final CHIRPS), so a past map can differ a little from the one printed in a report at the time.
- The archive year is the calendar year of the last pentad; pentads run 1–72 (six per month).
- subc-bc looks for the newest weekly issue folder (a Thursday) and falls back up to three weeks when a map is not posted yet.
- Several maps side by side (e.g. the last 1, 6 and 18 pentads): fetch each, then `figure-panels`.
