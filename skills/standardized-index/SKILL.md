---
name: standardized-index
description: "Compute a standardized index such as SPI or SPEI from a monthly weather-skills Zarr: accumulate over N months, then compare each value with the same calendar month in a reference period, either by rank (Gringorten plotting positions, no fitted distribution, works for P − ETo, temperature or soil moisture) with a fitted gamma distribution (the classic McKee SPI, as in the CHC Early Estimates), or with a fitted log-logistic distribution on rainfall minus reference evapotranspiration (the SPEI of Vicente-Serrano), and convert to a standard normal score. Use for drought monitoring (SPI-3, SPEI-6), seasonal anomaly maps on one scale, or inputs to ENSO composites."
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
uv run ${CLAUDE_SKILL_DIR}/scripts/standardize.py -i MONTHLY.zarr -o OUT.zarr [-v VAR] [--window N] [--reference YYYY-YYYY] [--min-years N] [--distribution empirical|gamma|log-logistic] [--pet VAR [--pet-input PET.zarr]] [--name spi]
```

### Arguments
- `--input`, `-i` — Zarr with at most one value per calendar month on `time` (labels anywhere in the month), any other dims (`latitude`, `longitude`, `station`, `number`). Rates or amounts.
- `--variable`, `-v` — variable to standardize; repeat for several. Default: every variable on `time`.
- `--window` — accumulation in months, ending on each month: `3` gives SPI-3, and its February value covers DJF. Default: 1.
- `--reference` — reference years `YYYY-YYYY` (e.g. `1991-2020`). Default: every year in the input.
- `--min-years` — fewest reference values per calendar month and cell; fewer gives NaN. Default: 20.
- `--distribution` — `empirical`: rank among the reference values with Gringorten plotting positions, no fit. `gamma`: fit a gamma distribution to the reference values by maximum likelihood (zeros mixed in by their share) and read the probability from it; values must be ≥ 0. `log-logistic`: fit a three-parameter log-logistic by unbiased L-moments, as in the SPEI; negative values are fine. Default: `log-logistic` with `--pet`, else `empirical`.
- `--pet` — potential or reference ET variable (e.g. `eto` from `eto-fetch`). The skill standardizes the water balance P − PET, with P the one `-v` variable (or the only other variable on `time`), PET converted to P's units. Default: none.
- `--pet-input` — Zarr holding `--pet` when it is not in `--input`; it must be on the same grid. Times are matched by month. Default: `--input`.
- `--name` — output suffix: `spi`, `spei`, `ssi`… Default: `spei` with `--pet`, else `spi`.
- `--output`, `-o` — output Zarr.

### Output
- `VAR_<name>` on the input dims, `units: "1"`, attrs `accumulation_months`, `reference_period`, `standardized_variable` (`precip - eto` for SPEI), `distribution`.
- `time` = each window's last month (month start); CF `time_bounds` span the whole window. Months before the first full window are dropped; with `--window 1` only the input's own months are written.
- Negative is drier (or colder) than usual. With `empirical` and n reference years the index is bounded: ±2.08 for 30 years, ±2.35 for 60 (±1.91 for 20). Common classes: −1 to −1.5 moderate, −1.5 to −2 severe, ≤ −2 extreme drought; with 30 years only the record value reaches −2.

### Notes
- Daily or dekadal data exits 2: run `aggregate-temporal --period monthly` first (CHIRPS daily rates → monthly mean rates; rates and totals rank the same).
- A missing month is NaN and makes every window containing it NaN.
- SPEI: aggregate rainfall and ETo to monthly mean rates on one grid (`coarsen` CHIRPS onto the 0.5° ETo grid), then pass `--pet eto`. Use a reference of at least 30 years.
- Compare indices built on the same reference period: the bounds above depend on its length.
- Unlike `standardize-anomaly` (a z-score, (x − mean) / std), both methods handle skewed rainfall. `empirical` gives ties, such as many zero-rain months, their average rank. `gamma` puts a zero at the share of zero years and can go beyond the empirical bounds (clipped at ±4.75); fewer than 3 distinct positive reference values give NaN.
- `gamma` is for rainfall; it exits 2 on negative values (SPEI, anomalies).
- `log-logistic` gives NaN where fewer than 3 reference values exist or all are equal, and clips at ±4.75 beyond the fitted distribution's bound.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/standardize.py -i chirps_sadc_monthly.zarr -o chirps_sadc_spi3.zarr -v precip --window 3 --reference 1991-2020
```
Writes SPI-3 for every month of the CHIRPS record over southern Africa against 1991–2020; select February for DJF.

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/standardize.py -i chirps_sadc_monthly_0p5.zarr --pet eto --pet-input eto_sadc_monthly.zarr -o sadc_spei6.zarr --window 6 --reference 1991-2020
```
Writes `precip_spei` (SPEI-6) from monthly CHIRPS coarsened to the ETo grid and monthly `eto-fetch` reference ET.

## Details

Following Farahmand & AghaKouchak (2015), as used by Magadzire et al. (2026): for each calendar month and cell, a value's empirical probability is p = (i − 0.44) / (n + 0.12), with i its rank among the n reference values (ties averaged). A value from a year outside the reference period is ranked as if added to the reference sample (n + 1 values). The index is Φ⁻¹(p).

With `--distribution gamma` (McKee et al. 1993): a gamma shape and scale are fitted by maximum likelihood (location 0) to the positive reference values for each calendar month and cell, starting from Thom's estimate. With q the share of zero reference values, H(x) = q + (1 − q)·G(x), and the index is Φ⁻¹(H(x)). This reproduces the SPI of the CHC Early Estimates to within 0.002 on average when given the same window totals and the 1996–2025 reference.

With `--distribution log-logistic` (Vicente-Serrano et al. 2010; Beguería et al. 2014, the R `SPEI` package's default): the unbiased probability-weighted moments of the reference values give the L-moments λ1, λ2 and τ3. Hosking's generalized logistic, the three-parameter log-logistic, has k = −τ3, α = λ2·sin(kπ)/(kπ) and ξ = λ1 − α(1/k − π/sin(kπ)). Its CDF is F(x) = 1/(1 + e^−y), with y = −ln(1 − k(x − ξ)/α)/k, and the index is Φ⁻¹(F). The fit and CDF agree with `lmoments3` to 4 decimals.
