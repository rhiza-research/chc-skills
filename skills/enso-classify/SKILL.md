---
name: enso-classify
description: "Classify every ENSO year (July to June) in a RONI record as El Niño, La Niña or neutral, graded weak, moderate, strong or very strong, using NOAA's rule of at least five overlapping 3-month seasons at ±0.5 °C, plus the phase from the DJF season alone. Prints a table, a year list, or JSON. Use to pick El Niño or La Niña analog years by strength for composites, or to state the current event's class in a briefing."
license: MIT
compatibility: Requires Python 3.12 and uv. Works on a Zarr from iod-enso-fetch; no network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/classify.py *)
metadata:
  catalog-group: transforms
---

# enso-classify

Turns a RONI series into one row per ENSO year: phase, strength, peak, DJF value and DJF-only phase.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/classify.py -i RONI.zarr [--phase el_nino|la_nina|neutral] [--min-strength weak|moderate|strong|very_strong] [--by event|djf] [--years YYYY-YYYY] [--include-provisional] [--emit table|years|json]
```

### Arguments
- `--input`, `-i` — monthly Zarr of overlapping 3-month seasons with time = middle month: `iod-enso-fetch --index roni -o roni.zarr`.
- `--variable`, `-v` — index variable. Default: `roni`, else the only time series in the input.
- `--threshold` — event threshold in °C. Default: 0.5.
- `--min-seasons` — consecutive seasons at or beyond the threshold that make an event. Default: 5.
- `--phase` — keep only years of this phase. Default: all years.
- `--min-strength` — with `--phase el_nino` or `la_nina`, the weakest class kept: `moderate` keeps the paper's pooled moderate-to-strong set. Default: `weak`.
- `--by` — `event` (the five-season rule) or `djf` (the DJF value alone at ±threshold, graded by |DJF|). Default: `event`.
- `--years` — keep ENSO years `YYYY` or `YYYY-YYYY`. Default: all.
- `--include-provisional` — also keep years whose DJF is not observed yet or whose event is still running.
- `--emit` — stdout: `table`, `years` (space-separated, for loops and `analog-composite --years`), or `json`. Default: `table`.

### Output
- One row per ENSO year `Y` (July `Y` to June `Y+1`, labelled `Y/Y+1`; `years` prints `Y`, the year the event develops).
- `phase`: the event covering the year's DJF season, else neutral. `strength`: the event's peak |RONI|: weak below 1.0, moderate 1.0–1.49, strong 1.5–1.99, very strong 2.0 and above. A multi-year event gives every year it covers the same peak.
- `djf`, `djf_phase`: the DJF value and its phase alone. `event`: first and last season (middle months) of the run.
- `provisional`: DJF not in the data yet or the run reaches the end of the record (it may still grow or fail to reach five seasons).
- stderr: the record span and how many years were kept.

### Notes
- Index years are El Niño years labelled by the developing year: `1997` is the 1997/98 event, whose DJF falls in early 1998. Fetch an analog season with that offset in mind (DJF of `Y` runs Dec `Y` to Feb `Y+1`).
- Leave the target year out with `--years` when building analogs for it.
- Strength uses CPC's unrounded values; a peak of 1.46 is moderate.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/classify.py -i roni.zarr --phase el_nino --min-strength moderate --years 1981-2025 --emit years
```
Prints the moderate-to-strong El Niño years since 1981 (1982 1986 1991 1992 1994 1997 2002 2009 2015 2023), the analog set for a southern Africa El Niño composite.

## Details

The rule is NOAA CPC's for its ENSO table, as used by Magadzire et al. (2026) for southern Africa. RONI (Relative Oceanic Niño Index) subtracts the tropical-mean SST anomaly from Niño3.4, so warming does not read as El Niño. A missing month breaks a run. A run reaching the end of the record is kept as provisional even when shorter than `--min-seasons`, so a developing event shows up before it qualifies.
