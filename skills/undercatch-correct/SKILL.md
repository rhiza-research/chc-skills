---
name: undercatch-correct
description: "Scale a precipitation Zarr by the monthly Legates-Willmott gauge undercatch correction factors that CHIRPS3 applies to its gauges: multiply raw gauge, station or satellite rainfall (TAHMO, RFE2, IMERG) up to CHIRPS3's corrected level, or divide a CHIRPS3 or CHIRPS3-trained forecast down to the uncorrected level. Use before verifying or comparing CHIRPS3, or a forecast calibrated to CHIRPS3, against uncorrected observations, so the comparison carries no systematic dry bias. Works on gridded and station Zarrs, observed or forecast."
license: MIT
compatibility: Requires Python 3.12 and uv. Reads the 12 monthly 0.5° GeoTIFFs over HTTPS from data.chc.ucsb.edu (public, no credentials) with rasterio, about 1 MB per month used. Set UNDERCATCH_FACTORS_DIR (optional) to a local folder holding copies of them.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/undercatch.py *)
metadata:
  catalog-group: transforms
---

# undercatch-correct

Rain gauges catch less than actually falls, mostly because wind carries drops and snow past the orifice. CHIRPS3 corrects for this: CHPclim and every gauge blended into CHIRPS3 are multiplied by the Legates-Willmott monthly correction factors (1.0–3.0; about 1.05–1.14 over Kenya). Uncorrected rainfall such as TAHMO stations, RFE2 or IMERG is therefore drier than CHIRPS3 by that factor, which shows up as a wet bias in any CHIRPS3 product or CHIRPS3-trained forecast scored against it.

This skill removes that mismatch in one of two ways:
- default: multiply the uncorrected "truth" by the factor, bringing it to CHIRPS3's level;
- `--remove`: divide CHIRPS3, or a forecast calibrated to CHIRPS3 (KMSA downscaled forecasts, CHC SubC), by the factor, bringing it to the uncorrected level.

Correct one side of a comparison, not both. Say in the result which side was corrected.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/undercatch.py -i IN.zarr -v VAR [--remove] [--factors-dir DIR_OR_URL] -o OUT.zarr
```

### Arguments
- `-i`, `--input` — gridded or station (`point_id`) Zarr with `latitude`/`longitude` and `time`; forecasts with a `step` lead axis work too.
- `-v`, `--variable` — the precipitation variable to scale. Rates, totals and accumulations all work, since the factor is a ratio. Other variables pass through unchanged.
- `--remove` — divide instead of multiply.
- `--factors-dir` — folder or URL with `legates_corrfactor_0.5Deg.90N90S.MM.tif`. Default: `$UNDERCATCH_FACTORS_DIR`, else the CHC server.
- `--output`, `-o` — output Zarr.

### Output
The input with `VAR` scaled, same dims, coords and units. `VAR` gains the attr `undercatch_correction` (`Legates-Willmott factor applied` or `... divided out`). stderr gives the months used and the factor range and mean.

### Example
TAHMO stations brought to CHIRPS3's level before `verify`:
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/undercatch.py -i tahmo.zarr -v precip -o tahmo_lw.zarr
```
A CHIRPS3-trained weekly forecast scored against uncorrected IMERG instead:
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/undercatch.py -i kmsa_weekly.zarr -v precip --remove -o kmsa_weekly_uncorrected.zarr
```

## Details
- Each value takes the factor of its month and of the 0.5° cell holding its point. The month is that of the valid date: `time` for observations, `time + step` for forecasts. A window that crosses a month end (a week from 29 October) takes the month of its time label; neighbouring months differ by about 0.01–0.03 over East Africa.
- The factors are a long-term climatology, the same every year.
- A variable that already has `undercatch_correction` is refused (exit 2), so a field is never corrected twice.

### Errors
- Unknown `--variable`, no `time`, no `latitude`/`longitude`, missing station coordinates, an already-corrected variable, or a missing local factor file — exit 2.
- A factor file that cannot be read or is not a 360 × 720 grid — exit 1.
