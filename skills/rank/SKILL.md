---
name: rank
description: "Rank every value of a weather-skills Zarr against the other values along a dimension (by default time), cell by cell: rank 1 is the driest or smallest (or the wettest with --descending), optionally against a reference period only, with the number of values each rank is out of. Use for historical rank maps such as \"driest 6 pentads since 1981\", record checks, or to place one season among all years on record."
license: MIT
compatibility: Requires Python 3.12 and uv. Works on Zarrs from other skills; no network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/rank.py *)
metadata:
  catalog-group: transforms
---

# rank

Ranks each value along a dim among the values at the same cell or station.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/rank.py -i IN.zarr -o OUT.zarr [--dim time] [-v VAR] [--reference YYYY-YYYY] [--ties average|min|max] [--descending] [--min-count N]
```

### Arguments
- `--input`, `-i` — Zarr with the dim to rank along, e.g. one season total per year on `time`. Any other dims (`latitude`, `longitude`, `station`, `number`).
- `--dim` — dim to rank along. Default: `time`.
- `--variable`, `-v` — variable to rank; repeat for several. Default: every variable with `--dim`.
- `--reference` — with `--dim time`: rank against the entries in these years, `YYYY-YYYY`. An entry outside them is ranked as if added to them. Default: every entry.
- `--ties` — rank of equal values: `average` (2.5 for a tie for 2nd), `min` (2) or `max` (3). Default: `average`.
- `--descending` — rank 1 is the largest (wettest) value. Default: rank 1 is the smallest (driest).
- `--min-count` — fewest values to rank among; fewer gives NaN. Default: 10.
- `--output`, `-o` — output Zarr.

### Output
- `VAR_rank` on the input's dims, `units: "1"`, attrs `ties`, `rank_order`, `rank_dim`.
- `VAR_rank_count` (int): how many values the rank is out of (the finite reference values, plus one for an entry outside the reference); 0 where the rank is NaN.
- NaN values get NaN ranks and are left out of the others' ranks. Attr `rank_reference` with `--reference`.

### Notes
- Rank only like with like: one value per year for the same window (e.g. 6 Nov – 5 Dec of every year), built with `aggregate-temporal` and `convert-to-totals` per year and joined with `concat`. Ranking a daily series ranks days against each other.
- To keep only the latest entry, run `select --dim time --index -1` on the output.
- Rank 1 of 46 with `--descending` off is the driest on record.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/rank.py -i chirps_kenya_nov06_dec05_1981-2026.zarr -o rank_kenya.zarr
```
Ranks the 6 Nov – 5 Dec CHIRPS total of each year 1981–2026 over Kenya, 1 = driest; the 2026 entry is CHC's Early Estimate rank map.
