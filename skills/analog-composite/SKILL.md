---
name: analog-composite
description: "Composite a seasonal field (one value per year: rainfall, Tmax, SPI, dry-spell days) over a list of analog years, such as moderate-to-strong El Niño years, against its reference climatology: composite anomaly, percent of average, how often the analogs fell in the lower or upper tercile and quintile, and two significance tests (Wilcoxon–Mann–Whitney, and a bootstrap after Theil–Sen detrending). Use for ENSO impact maps and analog-year outlooks of a season."
license: MIT
compatibility: Requires Python 3.12 and uv. Works on Zarrs from other skills; no network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/composite.py *)
metadata:
  catalog-group: transforms
---

# analog-composite

Compares the analog years of a yearly series with every year in a reference period, cell by cell or station by station.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/composite.py -i SEASONAL.zarr -o OUT.zarr --years "Y1 Y2 ..." [--year-offset N] [--month M] [--reference YYYY-YYYY] [-v VAR] [--bootstrap N] [--no-detrend] [--seed N]
```

### Arguments
- `--input`, `-i` — Zarr with one value per year on `time` (a season's mean, total or index), any other dims; or a monthly series with `--month`.
- `--variable`, `-v` — variable to composite; repeat for several. Default: every variable on `time`.
- `--years` — analog years: `"1982 1997 2015"`, `1982,1997`, `1981-1985`; repeatable. Required. Paste `enso-classify --emit years` output here.
- `--year-offset` — added to every analog year before matching the input's years. `enso-classify` labels an event by its onset year, so a season after New Year (DJF labelled in February, JFM) needs `1`. Default: 0.
- `--month` — use only the time steps in this calendar month, e.g. `2` for SPI-3 ending in February (DJF). Default: all.
- `--reference` — climatology years `YYYY-YYYY` (the paper uses `1991-2020`). Default: every year in the input. The Wilcoxon test and bootstrap always use every year.
- `--bootstrap` — random-year composites for `p_bootstrap`; `0` skips it. Default: 500.
- `--no-detrend` — bootstrap raw values. Default: remove each cell's Theil–Sen trend first, so a warming trend alone does not make recent analogs look robust.
- `--seed` — bootstrap seed. Default: 0.
- `--output`, `-o` — output Zarr.

### Output
For each variable `VAR`, on the input's non-time dims:
- `VAR_composite`, `VAR_climatology_mean` (input units), `VAR_anomaly` (°C becomes `delta_degC`), `VAR_percent_of_average` (`%`, NaN where the mean is 0).
- `VAR_frequency_lower_tercile`, `_upper_tercile`, `_lower_quintile`, `_upper_quintile`: share of analog years beyond the reference terciles / 20th and 80th percentiles (expected 0.33 and 0.2 by chance).
- `VAR_dominant_tercile`: −1 lower, 0 middle, 1 upper.
- `VAR_p_wilcoxon`: two-sided Wilcoxon–Mann–Whitney p, analogs against the other years. `VAR_p_bootstrap`: two-sided p of the composite anomaly among random composites of the same size. `VAR_analog_count`.
- Attrs `analog_years` (after the offset), `reference_period`, `composite_month`, `bootstrap_samples`, `bootstrap_detrended`.

### Notes
- Build the input per season first: `aggregate-temporal --period monthly`, then `standardized-index --window 3` or a 3-month mean, and `--month` for the season's last month.
- Adverse direction depends on the variable: low is adverse for rainfall and SPI, high for Tmax, ETo and dry-spell days. Read `lower` or `upper` accordingly. A common confidence rule is p < 0.1 in both tests.
- Keep the target year out of `--years`; leave it in the input so its own value can be compared later.
- Missing values are skipped per cell; `analog_count` shows how many analogs remained.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/composite.py -i chirps_sadc_spi3.zarr -o elnino_djf_spi3.zarr -v precip_spi --month 2 --years "1982 1986 1991 1992 1994 1997 2002 2009 2015 2023" --year-offset 1 --reference 1991-2020
```
Composites DJF SPI-3 over southern Africa for the ten moderate-to-strong El Niño years since 1981, with tercile frequencies and significance.
