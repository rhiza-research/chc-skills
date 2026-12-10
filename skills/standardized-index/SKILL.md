---
name: standardized-index
description: "Compute a non-parametric standardized index such as SPI or SPEI from a monthly weather-skills Zarr: accumulate over N months, rank each value against the same calendar month in a reference period with Gringorten plotting positions, and convert to a standard normal score. No distribution is fitted, so it works for rainfall, P − ETo, temperature or soil moisture. Use for drought monitoring (SPI-3, SPEI-6), seasonal anomaly maps on one scale, or inputs to ENSO composites."
license: MIT
compatibility: Requires Python 3.12 and uv. Works on Zarrs from other skills; no network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/standardize.py *)
metadata:
  catalog-group: transforms
---

# standardized-index

Writes `VAR_spi` (or `VAR_<name>`) for each variable: the standard normal score of each month's accumulated value among the same calendar month in the reference years.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/standardize.py -i MONTHLY.zarr -o OUT.zarr [-v VAR] [--window N] [--reference YYYY-YYYY] [--min-years N] [--name spi]
```

### Arguments
- `--input`, `-i` — Zarr with at most one value per calendar month on `time` (labels anywhere in the month), any other dims (`latitude`, `longitude`, `station`, `number`). Rates or amounts.
- `--variable`, `-v` — variable to standardize; repeat for several. Default: every variable on `time`.
- `--window` — accumulation in months, ending on each month: `3` gives SPI-3, and its February value covers DJF. Default: 1.
- `--reference` — reference years `YYYY-YYYY` (e.g. `1991-2020`). Default: every year in the input.
- `--min-years` — fewest reference values per calendar month and cell; fewer gives NaN. Default: 20.
- `--name` — output suffix: `spi`, `spei`, `ssi`… Default: `spi`.
- `--output`, `-o` — output Zarr.

### Output
- `VAR_<name>` on the input dims, `units: "1"`, attrs `accumulation_months`, `reference_period`, `standardized_variable`.
- `time` = each window's last month (month start); CF `time_bounds` span the whole window. Months before the first full window are dropped; with `--window 1` only the input's own months are written.
- Negative is drier (or colder) than usual. With n reference years the index is bounded: ±2.08 for 30 years, ±2.35 for 60 (±1.91 for 20). Common classes: −1 to −1.5 moderate, −1.5 to −2 severe, ≤ −2 extreme drought; with 30 years only the record value reaches −2.

### Notes
- Daily or dekadal data exits 2: run `aggregate-temporal --period monthly` first (CHIRPS daily rates → monthly mean rates; rates and totals rank the same).
- A missing month is NaN and makes every window containing it NaN.
- SPEI: subtract monthly reference ET from rainfall in the same units with `difference`, then run this with `--name spei`.
- Compare indices built on the same reference period: the bounds above depend on its length.
- Unlike `standardize-anomaly` (a z-score, (x − mean) / std), this ranks values, so skewed rainfall and dry-season zeros are handled without a fitted distribution. Ties, such as many zero-rain months, share their average rank.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/standardize.py -i chirps_sadc_monthly.zarr -o chirps_sadc_spi3.zarr -v precip --window 3 --reference 1991-2020
```
Writes SPI-3 for every month of the CHIRPS record over southern Africa against 1991–2020; select February for DJF.

## Details

Following Farahmand & AghaKouchak (2015), as used by Magadzire et al. (2026): for each calendar month and cell, a value's empirical probability is p = (i − 0.44) / (n + 0.12), with i its rank among the n reference values (ties averaged). A value from a year outside the reference period is ranked as if added to the reference sample (n + 1 values). The index is Φ⁻¹(p).
