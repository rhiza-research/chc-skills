---
name: align-time
description: "Put one or more weather-skills Zarrs on one shared time axis (or forecast lead axis), each written as its own output. The axis is copied from another Zarr, given as a list of dates, generated from a date range and spacing, or taken from the inputs (labels all of them share, or any of them has). Values are only kept, dropped, or added as NaN, never interpolated or averaged, and inputs whose samples cover different windows (daily against weekly) are refused. Use to line series up date for date before plotting or comparing them, to show gaps in a record as explicit NaN dates, or to cut a dataset to another one's dates."
license: MIT
compatibility: Requires Python 3.12 and uv.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/align_time.py *)
metadata:
  catalog-group: transforms
---

# align-time

Reindexes each input onto one `time` (or `step`) axis by exact label match.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/align_time.py -i A.zarr [-i B.zarr ...] -o A_out.zarr [-o B_out.zarr ...] \
  (--reference REF.zarr | --times T[,T ...] | --start-time YYYY-MM-DD --end-time YYYY-MM-DD --spacing S | --join inner|outer) \
  [--time-dim time|step]
```

### Arguments
- `--input`, `-i` — Zarr to align, gridded or station; repeat for several.
- `--output`, `-o` — output Zarr; one per `-i`, in the same order.
- `--reference` — Zarr whose labels become the axis. It can be one of the inputs. It is not written out.
- `--times` — the axis as labels, comma-separated or repeated: dates (`2026-03-01`, `2026-03-01T06:00`, UTC) on `time`, leads (`7D`, `36h`) on `step`. Output is sorted.
- `--start-time`, `--end-time` — generate the axis over these dates, both included; `time` only. Needs `--spacing`.
- `--spacing` — step of the generated axis: `1 day`, `6 hour`, `7 day`, or `1 month` (month starts; `--start-time` on the 1st). It must equal each input's `data_interval` (else its smallest label gap): the sample length, not the label gap. Overlapping windows (weekly forecasts from daily inits) fit none: use `--times` (Details).
- `--join` — the axis from the inputs: `inner` keeps labels every input has, `outer` labels any input has. Needs two or more inputs.
- `--time-dim` — `time` or `step`. Default: `time`, or `step` when no input has a `time` axis.

Pass exactly one of `--reference`, `--times`, `--start-time`/`--end-time`/`--spacing`, or `--join`.

### Output
One Zarr per input: the input with its axis replaced by the target labels. Variables, units, attrs, `data_interval` and other dims are unchanged. Labels the input lacks hold NaN; its labels off the axis are dropped. stderr gives the counts kept, dropped and added for each input.
- Added labels get `aggregation_coverage` 0 when the input carries it, and `{dim}_bounds` that follow the input's own bounds (a fixed offset from the label, or calendar months), else the window another input or the reference has at that label.
- Integer and boolean variables on the axis become floats when labels are added.

### Notes
- Labels match exactly, time of day included. Nothing is interpolated, filled or averaged.
- A generated axis keeps the inputs' clock (06 UTC days stay at 06:00). It fills gaps and extends the ends at the inputs' own spacing; to pick particular dates, use `--times`.
- Inputs whose samples differ in length (daily against weekly) exit 2: aggregate-temporal or regularize-time first. Other exits are under Details.
- Inputs with no `aggregation_period`, `data_interval` or bounds are matched on labels alone.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/align_time.py -i chirps_nairobi.zarr -i tahmo_nairobi.zarr \
  -o chirps_aligned.zarr -o tahmo_aligned.zarr --join outer
```
Puts daily CHIRPS and TAHMO rainfall on every day either one has, NaN where a source has no value, ready to plot as two series on one date axis.

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/align_time.py -i tahmo_nairobi.zarr -o tahmo_mam.zarr \
  --start-time 2026-03-01 --end-time 2026-05-31 --spacing "1 day"
```
Puts TAHMO stations on every day of March–May 2026, so days a station did not report show as NaN instead of missing dates.

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/align_time.py -i week3.zarr -o week3_rounds.zarr \
  --times 2026-03-02,2026-03-09,2026-03-16
```
Cuts week-3 forecasts from daily inits (7-day windows a day apart) to three round dates, NaN where a round has none.

## Details

Each of these stops with exit 2 and writes nothing:
- inputs (or the reference) whose samples differ in length: `aggregation_period`, else `data_interval`, so daily values aggregated to `1 day` still match a native daily product;
- one label standing for different windows in two datasets (`{dim}_bounds`, or label plus sample length), e.g. a field labelled at the end of its window against one labelled at the start;
- forecast inits on `time` (`standard_name: forecast_reference_time`) next to valid dates, or a forecast with leads on `step` when aligning `time`: run step-to-time first;
- an input with no label on the axis, inputs at different times of day, or input labels that fall between the generated ones;
- a `--spacing` other than an input's own spacing (weekly means on a daily range), and any `--spacing` for an input whose windows overlap (`data_interval` longer than its label gap): pass `--times` or `--reference`;
- cftime model calendars (convert-calendar first), and repeated or missing (NaT) labels;
- a non-numeric coordinate on the axis (a boolean `is_forecast`) when labels are added: remove it with drop `--name`;
- added labels of an input with `{dim}_bounds` whose windows neither the input's own bounds pattern nor another dataset gives.

### `--spacing` and overlapping windows

`--spacing` is compared with each input's `data_interval`, the length of one sample. Only an input without a `data_interval` is compared with the smallest gap between its labels. The two differ when windows overlap. Weekly forecasts from daily inits, put on valid dates, carry a `data_interval` of `7 day` with labels a day apart: `--spacing "1 day"` fails the spacing check, and `--spacing "7 day"` leaves input labels between the generated ones. So no generated axis can hold such a series, and the error says that the windows overlap. Pass the dates as one comma-separated `--times` list (third example), or copy them from another Zarr with `--reference`.

Other series keep a `data_interval` that matches a spacing:
- daily rolling windows from aggregate-temporal `--window` or accumulate `--stride "1 day"` keep `1 day`, so `--spacing "1 day"` fits them;
- daily data thinned to one day a week keeps `1 day` too: `--spacing "1 day"` fits (NaN on the days between), `"7 day"` does not.
