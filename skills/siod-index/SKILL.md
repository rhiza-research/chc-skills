---
name: siod-index
description: "Compute the Subtropical Indian Ocean Dipole (SIOD) index, the SST anomaly south of Madagascar minus west of Australia (Behera & Yamagata boxes), with its standardized value, phase and sustained events. Without input it reads NOAA OISST v2.1 monthly SST (1981-09 to last month) and reproduces the RAMP Lab SIOD Monitor; with a gridded SST-anomaly Zarr (forecast or observed) it gives the index per time, lead and member. Use for SIOD monitoring, southern Africa rainfall outlooks, or SIOD years for composites."
license: MIT
compatibility: Requires Python 3.12 and uv. Observed mode reads NOAA PSL's public OPeNDAP server (no credentials); with --input no network is needed.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/siod.py *)
metadata:
  catalog-group: transforms
---

# siod-index

West box (55–65°E, 37–27°S) minus east box (90–100°E, 28–18°S) SST anomaly.

## Usage

```bash
# Observed monthly index from NOAA OISST v2.1
uv run ${CLAUDE_SKILL_DIR}/scripts/siod.py -o siod.zarr [--start-time YYYY-MM-DD] [--end-time YYYY-MM-DD] [--reference 1991-2020]
# From an SST anomaly grid (e.g. a forecast)
uv run ${CLAUDE_SKILL_DIR}/scripts/siod.py -i SST_ANOM.zarr -v VAR -o siod_fc.zarr [--sd 0.70]
```

### Arguments
- `--input`, `-i` — SST anomaly Zarr covering both boxes (at least `15/50/-40/105`), any other dims (`time`, `step`, `number`). Omit to read OISST.
- `--variable`, `-v` — with `--input`: the anomaly variable. Required there.
- `--start-time`, `--end-time` — observed mode: months to keep. Default: the whole record.
- `--reference` — observed mode: years of the monthly climatology and of the SD, `YYYY-YYYY`. Default: `1991-2020`.
- `--lat-weighted` — weight box means by cos(latitude). Default: plain cell means, as RAMP Lab.
- `--sd` — with `--input`: SD in °C that standardizes the index. Default: `0.70`, the observed 1991–2020 value.
- `--phase-threshold` — phase is ±1 beyond ± this many SD. Default: `0.5`.
- `--event-threshold` — observed mode: an event needs the 3-month mean beyond ± this many SD. Default: `1.0`.
- `--event-months` — observed mode: for at least this many months. Default: `3`.
- `--output`, `-o` — output Zarr.

### Output
- `siod`, `west_anomaly`, `east_anomaly` in °C (the input's units with `--input`); observed mode adds `west_sst`, `east_sst`.
- `siod_std` (`siod` / SD), `siod_phase` (+1, 0, −1). Observed mode adds `siod_std_3mo` (centred 3-month mean, NaN at both ends) and `siod_event` (+1 / −1 in sustained events).
- Observed: monthly `time` (month start, `time_bounds`), `weather_skills_source=oisst`. With `--input`: the input's non-spatial dims and coords.
- Attrs `siod_sd`, `siod_reference_period`, `siod_box_mean`, the boxes and `references`.

### Notes
- Positive: warm south of Madagascar, cool off western Australia; Behera & Yamagata (2001) link positive events to wetter southern African summers.
- `--input` must already be an anomaly: subtract a climatology first (`clim-fetch` or `climatology`, then `difference`). Forecast anomalies against the model's own hindcast climatology are best.
- Observed mode always reads the full OISST record (about 15 s) because the climatology needs it; the latest month is preliminary for about two weeks.
- RAMP Lab marks the phase and event thresholds as provisional.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/siod.py -o siod_obs.zarr --start-time 2020-01-01
```
Writes the monthly SIOD from January 2020 to the latest OISST month, against 1991–2020.

## Details

Observed mode reads the two boxes from NOAA PSL's `sst.mon.mean.nc` (OISST v2.1, 0.25°), takes plain means of the cells in each box, removes the mean of each calendar month over `--reference`, and divides the index by its SD over all reference months (ddof 1). Checked against RAMP Lab's `siod_obs_monthly.csv` for 1981-09 to 2026-11: every column within 0.0005 (the CSV's rounding), phase and event identical in all 543 months; SD 0.698 °C.

References: Behera & Yamagata (2001), GRL 28, 327–330; Huang et al. (2021), J. Climate 34, 2923–2939 (OISST v2.1); RAMP Lab SIOD Monitor, https://ubramplab.org/tools/siod/.
