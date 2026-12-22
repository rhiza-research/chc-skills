# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.2",
#   "cftime",
#   "numpy",
#   "pandas",
#   "xarray",
# ]
# ///
"""Put one or more Zarrs on a shared time or lead axis, matching labels exactly."""

from __future__ import annotations

import re
import sys

from weather_skills_core import Dataset, UsageError, weather_skill
from weather_skills_core.decorator import INPUT_PATH_ATTR
from weather_skills_core.units import (
    AGGREGATION_COVERAGE_COORD,
    AGGREGATION_PERIOD_ATTR,
    DATA_INTERVAL_ATTR,
    parse_aggregation_period,
)

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

DAY_NS = 86_400 * 10**9
# int64 view of NaT: a label whose window is not known.
UNKNOWN = -(2**63)
INIT_TIME = "forecast_reference_time"


def _fmt(value, dim):
    """One label as text: a date (with the clock when not midnight) or a lead."""
    import pandas as pd

    if dim == "step":
        td = pd.Timedelta(int(value))
        return f"{td.days}D" if td.value % DAY_NS == 0 else str(td)
    ts = pd.Timestamp(int(value))
    if ts == ts.normalize():
        return ts.strftime("%Y-%m-%d")
    return ts.strftime("%Y-%m-%dT%H:%M" if ts.second == 0 else "%Y-%m-%dT%H:%M:%S")


def _clock(ns):
    minutes = int(ns) // 60_000_000_000
    return f"{minutes // 60:02d}:{minutes % 60:02d} UTC"


def _span(labels, dim):
    return f"{_fmt(labels[0], dim)} .. {_fmt(labels[-1], dim)}"


def _cell_key(text, name):
    """A sample length as a comparable key: ('ns', n) when fixed, ('month', n) when calendar."""
    try:
        q = parse_aggregation_period(str(text))
    except UsageError as err:
        raise UsageError(f"{name}: {err}") from None
    if str(q.units) in ("month", "year"):
        months = float(q.to("month").magnitude)
        if months <= 0 or not months.is_integer():
            raise UsageError(f"{name}: sample length {text!r} is not a whole number of months")
        return ("month", int(months))
    return ("ns", round(float(q.to("ns").magnitude)))


def _describe(key):
    unit, n = key
    if unit == "month":
        return f"{n} month"
    if n % DAY_NS == 0:
        return f"{n // DAY_NS} day"
    return f"{n / 3.6e12:g} hour"


def _bounds_name(ds, dim):
    name = ds[dim].attrs.get("bounds")
    if isinstance(name, str) and name in ds.variables:
        return name
    return f"{dim}_bounds" if f"{dim}_bounds" in ds.variables else None


def _months(labels):
    """Months since 1970 of int64-ns dates."""
    return labels.view("datetime64[ns]").astype("datetime64[M]").astype("int64")


def _is_month_start(labels):
    import numpy as np

    first = _months(labels).astype("datetime64[M]").astype("datetime64[ns]").view("int64")
    return bool(np.array_equal(first, labels))


def _add_months(labels, n):
    import numpy as np

    moved = (_months(labels) + n).astype("datetime64[M]").astype("datetime64[ns]").view("int64")
    return np.asarray(moved, dtype="int64")


class Axis:
    """One dataset's labels on the aligned dim, and what it says about each sample's window."""

    def __init__(self, ds, dim, name):
        import numpy as np

        self.ds = ds
        self.dim = dim
        self.name = name
        if dim not in ds.dims:
            if dim == "time" and "step" in ds.dims:
                raise UsageError(
                    f"{name} has leads on step and its init in a scalar time; run step-to-time "
                    "to put it on valid dates, or pass --time-dim step to align leads"
                )
            raise UsageError(f"{name} has no {dim} axis (dims: {', '.join(map(str, ds.dims))})")
        raw = np.asarray(ds[dim].values)
        want = "M" if dim == "time" else "m"
        if raw.dtype.kind != want:
            if raw.dtype.kind == "O":
                raise UsageError(
                    f"{name} has a model-calendar (cftime) {dim} axis; this skill takes the "
                    "standard calendar, so run convert-calendar --calendar standard first"
                )
            kind = "dates" if dim == "time" else "durations"
            raise UsageError(f"{name}: {dim} must hold {kind} (got {raw.dtype})")
        if np.isnat(raw).any():
            raise UsageError(f"{name} has missing (NaT) {dim} labels")
        self.labels = raw.astype(f"{want}8[ns]").view("int64")
        if np.unique(self.labels).size != self.labels.size:
            raise UsageError(f"{name} repeats {dim} labels; each label must appear once")
        self.init_axis = dim == "time" and ds[dim].attrs.get("standard_name") == INIT_TIME

        # Sample length: each variable's aggregation_period, else its data_interval.
        self.cells = {}
        self.intervals = set()
        for var in ds.data_vars:
            if dim not in ds[var].dims:
                continue
            attrs = ds[var].attrs
            text = attrs.get(AGGREGATION_PERIOD_ATTR) or attrs.get(DATA_INTERVAL_ATTR)
            if isinstance(text, str) and text.strip():
                self.cells[_cell_key(text, name)] = text.strip()
            native = attrs.get(DATA_INTERVAL_ATTR)
            if isinstance(native, str) and native.strip():
                self.intervals.add(_cell_key(native, name))

        # Where each sample starts and ends: CF bounds, else label + one sample length.
        self.bounds = _bounds_name(ds, dim)
        self.starts = self.ends = None
        if self.bounds is not None:
            edges = ds[self.bounds].transpose(dim, ...).values
            if edges.dtype.kind != want or edges.shape != (self.labels.size, 2):
                raise UsageError(f"{name}: {self.bounds} must hold a start and end per {dim} label")
            if np.isnat(edges).any():
                raise UsageError(f"{name}: {self.bounds} has missing (NaT) edges")
            self.starts, self.ends = edges.astype(f"{want}8[ns]").view("int64").T
        elif len(self.cells) == 1:
            unit, n = next(iter(self.cells))
            if unit == "ns":
                self.starts, self.ends = self.labels, self.labels + n
            elif dim == "time" and _is_month_start(self.labels):
                self.starts, self.ends = self.labels, _add_months(self.labels, n)

    def spacing(self):
        """The input's own spacing: its data_interval, else the smallest gap between labels."""
        import numpy as np

        if len(self.intervals) == 1:
            return next(iter(self.intervals))
        if self.labels.size < 2:
            return None
        ordered = np.sort(self.labels)
        if self.dim == "time" and _is_month_start(ordered):
            return ("month", int(np.diff(_months(ordered)).min()))
        return ("ns", int(np.diff(ordered).min()))

    def overlap(self):
        """(data_interval, smallest label gap) in ns when samples overlap, else None."""
        import numpy as np

        if len(self.intervals) != 1 or self.labels.size < 2:
            return None
        unit, n = next(iter(self.intervals))
        gap = int(np.diff(np.sort(self.labels)).min())
        if unit != "ns" or gap >= n:
            return None
        return n, gap

    def windows_for(self, labels):
        """Bounds for added labels, following the dataset's own pattern, or None."""
        import numpy as np

        lead = self.starts - self.labels
        tail = self.ends - self.labels
        if np.unique(lead).size == 1 and np.unique(tail).size == 1:
            return labels + lead[0], labels + tail[0]
        if self.dim == "time" and (lead == 0).all() and _is_month_start(self.labels):
            months = _months(self.ends) - _months(self.labels)
            if np.unique(months).size == 1 and _is_month_start(labels):
                return labels, _add_months(labels, int(months[0]))
        return None


def _parse_times(values, dim):
    import numpy as np
    import pandas as pd

    items = [v.strip() for value in values for v in value.split(",") if v.strip()]
    if not items:
        raise UsageError("--times holds no labels")
    out = []
    for item in items:
        if dim == "time":
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(T\d{2}(:\d{2}(:\d{2})?)?)?", item):
                raise UsageError(
                    f"--times {item!r} is not a date: use YYYY-MM-DD or YYYY-MM-DDTHH:MM "
                    "(UTC, no time zone)"
                )
            try:
                out.append(int(np.datetime64(item, "ns").view("int64")))
            except ValueError as err:
                raise UsageError(f"--times {item!r} is not a valid date: {err}") from None
        else:
            if not re.search(r"[A-Za-z]", item):
                raise UsageError(f"--times {item!r} needs a unit on step, e.g. 7D or 168h")
            try:
                out.append(pd.Timedelta(item).value)
            except ValueError as err:
                raise UsageError(f"--times {item!r} is not a duration: {err}") from None
    labels = np.asarray(out, dtype="int64")
    if np.unique(labels).size != labels.size:
        raise UsageError("--times repeats a label")
    return np.sort(labels)


def _overlap_error(ax):
    """The error for an input whose samples are longer than the gap between its labels."""
    length, gap = ax.overlap()
    return UsageError(
        f"{ax.name} has samples {_describe(('ns', length))} long (its data_interval) but labels "
        f"{_describe(('ns', gap))} apart, so its windows overlap (weekly values from daily "
        "inits, say). A generated axis steps by each input's data_interval, so no --spacing "
        "fits it: list the dates with --times, comma-separated (--times "
        "2026-03-02,2026-03-09,2026-03-16), or copy them from another Zarr with --reference"
    )


def _generate(start_time, end_time, spacing, axes):
    """Labels from --start-time to --end-time (whole days, inclusive) every --spacing."""
    import numpy as np

    key = _cell_key(spacing, "--spacing")
    if key[1] <= 0:
        raise UsageError(f"--spacing {spacing!r} must be positive")
    for ax in axes:
        own = ax.spacing()
        if own is not None and own != key:
            if ax.overlap() is not None:
                raise _overlap_error(ax)
            raise UsageError(
                f"{ax.name} has a spacing of {_describe(own)} (its data_interval, else the gap "
                f"between its labels), but --spacing is {spacing!r}. "
                "A generated axis fills gaps and extends an input at its own spacing; to pick "
                "particular dates pass --times, and to change the sample length run "
                "aggregate-temporal (longer) or regularize-time (shorter) first"
            )

    # The axis keeps the inputs' own clock, so 06-06 UTC days stay at 06:00.
    period = DAY_NS if key[0] == "month" else min(key[1], DAY_NS)
    clocks = {ax.name: sorted({int(v) for v in ax.labels % DAY_NS % period}) for ax in axes}
    offsets = {o for found in clocks.values() for o in found}
    if len(offsets) > 1:
        detail = "; ".join(
            f"{name} at {', '.join(_clock(o) for o in found)}" for name, found in clocks.items()
        )
        raise UsageError(
            f"the inputs' labels fall at different times ({detail}), so they never share a "
            "label; put them on one day start first (aggregate-temporal --day-start-hour)"
        )
    offset = offsets.pop()

    start = int(np.datetime64(start_time, "ns").view("int64"))
    stop = int(np.datetime64(end_time, "ns").view("int64")) + DAY_NS
    if key[0] == "month":
        if not _is_month_start(np.asarray([start], dtype="int64")):
            raise UsageError(f"--spacing {spacing!r} needs a --start-time on the 1st of a month")
        first = int(_months(np.asarray([start], dtype="int64"))[0])
        last = int(_months(np.asarray([stop - 1], dtype="int64"))[0])
        months = np.arange(first, last + 1, key[1]).astype("datetime64[M]")
        labels = months.astype("datetime64[ns]").view("int64") + offset
    else:
        labels = np.arange(start + offset, stop, key[1], dtype="int64")
    labels = labels[labels < stop]
    if labels.size == 0:
        raise UsageError("--start-time .. --end-time holds no label at that --spacing")

    for ax in axes:
        inside = ax.labels[(ax.labels >= start) & (ax.labels < stop)]
        off = np.sort(inside[~np.isin(inside, labels)])
        if off.size:
            if ax.overlap() is not None:
                raise _overlap_error(ax)
            raise UsageError(
                f"{ax.name} has labels between the generated ones (first {_fmt(off[0], 'time')}; "
                f"the axis starts {_fmt(labels[0], 'time')} every {spacing}); "
                "start --start-time on one of its labels"
            )
    return labels


@weather_skill(name="align-time", version=_SKILL_VERSION)
@weather_skill.argument(
    "-i",
    "--input",
    type=Dataset("any"),
    action="append",
    required=True,
    dest="ds",
    help="Zarr to align; repeat for several, with one -o each in the same order.",
)
@weather_skill.argument(
    "--reference",
    type=Dataset("any"),
    help="Zarr whose time (or step) labels become the axis.",
)
@weather_skill.argument(
    "--times",
    action="append",
    help="Labels for the axis, comma-separated or repeated: dates, or leads such as 7D on step.",
)
@weather_skill.argument("--start-time", help="First date of a generated axis.")
@weather_skill.argument("--end-time", help="Last date of a generated axis (included).")
@weather_skill.argument(
    "--spacing", help="Step of a generated axis: '1 day', '6 hour', '7 day', '1 month'."
)
@weather_skill.argument(
    "--join",
    choices=("inner", "outer"),
    help="Axis from the inputs: labels all of them have (inner) or any of them has (outer).",
)
@weather_skill.argument(
    "--time-dim",
    choices=("time", "step"),
    help="Axis to align. Default: time, or step when no input has a time axis.",
)
def align_time(
    ds,
    output,
    reference=None,
    times=None,
    start_time=None,
    end_time=None,
    spacing=None,
    join=None,
    time_dim=None,
    **kwargs,
):
    """Put one or more Zarrs on a shared time or lead axis, matching labels exactly."""
    import numpy as np

    inputs = list(ds)
    outputs = output if isinstance(output, list) else [output]
    if len(outputs) != len(inputs):
        raise UsageError(
            f"pass one -o per -i, in the same order: got {len(inputs)} input(s) and "
            f"{len(outputs)} output(s)"
        )
    generated = any(v is not None for v in (start_time, end_time, spacing))
    chosen = [
        flag
        for flag, on in (
            ("--reference", reference is not None),
            ("--times", bool(times)),
            ("--start-time/--end-time/--spacing", generated),
            ("--join", join is not None),
        )
        if on
    ]
    if len(chosen) != 1:
        got = f" (got {', '.join(chosen)})" if chosen else ""
        raise UsageError(
            "choose the axis with exactly one of --reference, --times, "
            f"--start-time/--end-time/--spacing or --join{got}"
        )
    if generated and None in (start_time, end_time, spacing):
        raise UsageError("a generated axis needs all of --start-time, --end-time and --spacing")
    if join is not None and len(inputs) < 2:
        raise UsageError("--join needs at least two inputs")

    dim = time_dim or ("time" if any("time" in item.dims for item in inputs) else "step")
    if generated and dim != "time":
        raise UsageError(
            "--start-time/--end-time/--spacing build a date axis; on step pass the leads "
            "with --times, or use --reference or --join"
        )
    axes = [
        Axis(item, dim, f"input {i + 1} ({item.attrs.get(INPUT_PATH_ATTR, '?')})")
        for i, item in enumerate(inputs)
    ]
    ref = None
    if reference is not None:
        ref = Axis(reference, dim, f"reference ({reference.attrs.get(INPUT_PATH_ATTR, '?')})")
    everyone = ([ref] if ref else []) + axes

    # Forecast inits and valid dates are different axes.
    if len({ax.init_axis for ax in everyone}) > 1:
        inits = ", ".join(ax.name for ax in everyone if ax.init_axis)
        raise UsageError(
            f"{inits} holds forecast inits on time, the others valid dates; run step-to-time "
            "on the forecast first so all are on valid dates"
        )

    # Every dataset that states its sample length must state the same one.
    stated = [ax for ax in everyone if ax.cells]
    for ax in stated[1:]:
        if set(ax.cells) != set(stated[0].cells):
            raise UsageError(
                f"{ax.name} has samples {', '.join(sorted(ax.cells.values()))} long and "
                f"{stated[0].name} {', '.join(sorted(stated[0].cells.values()))}, so one label "
                "would mean different windows; put them on one sample length first "
                "(aggregate-temporal to a longer one, regularize-time to split longer or "
                "overlapping samples)"
            )

    if ref is not None:
        target = np.sort(ref.labels)
    elif times:
        target = _parse_times(times, dim)
    elif generated:
        target = _generate(start_time, end_time, spacing, axes)
    elif join == "inner":
        target = np.sort(axes[0].labels)
        for ax in axes[1:]:
            target = np.intersect1d(target, ax.labels)
        if target.size == 0:
            spans = "; ".join(f"{ax.name}: {_span(np.sort(ax.labels), dim)}" for ax in axes)
            raise UsageError(f"the inputs share no {dim} label ({spans})")
    else:
        target = np.unique(np.concatenate([ax.labels for ax in axes]))

    # A label must stand for the same window in every dataset that says which window it is.
    t_start = np.full(target.size, UNKNOWN, dtype="int64")
    t_end = np.full(target.size, UNKNOWN, dtype="int64")
    owner = np.full(target.size, -1, dtype="int64")
    for k, ax in enumerate(everyone):
        if ax.starts is None:
            continue
        _, at, own = np.intersect1d(target, ax.labels, return_indices=True)
        known = t_start[at] != UNKNOWN
        clash = known & ((t_start[at] != ax.starts[own]) | (t_end[at] != ax.ends[own]))
        if clash.any():
            j = int(np.flatnonzero(clash)[0])
            other = everyone[int(owner[at[j]])]
            raise UsageError(
                f"{ax.name} and {other.name} both have {dim} {_fmt(target[at[j]], dim)}, for "
                f"different windows ({_fmt(ax.starts[own[j]], dim)} to "
                f"{_fmt(ax.ends[own[j]], dim)} against {_fmt(t_start[at[j]], dim)} to "
                f"{_fmt(t_end[at[j]], dim)}); put them on the same windows first"
            )
        new = ~known
        t_start[at[new]], t_end[at[new]] = ax.starts[own[new]], ax.ends[own[new]]
        owner[at[new]] = k

    print(f"target {dim}: {target.size} labels, {_span(target, dim)}", file=sys.stderr)
    values = target.view("datetime64[ns]" if dim == "time" else "timedelta64[ns]")
    results = []
    for ax in axes:
        present = np.isin(target, ax.labels)
        kept = int(present.sum())
        if kept == 0:
            raise UsageError(
                f"{ax.name} shares no {dim} label with the axis ({_span(np.sort(ax.labels), dim)} "
                f"against {_span(target, dim)}); labels must match exactly, time of day included"
            )
        added = target.size - kept
        if added:
            out = _pad(ax, values, present, t_start, t_end)
        else:
            out = ax.ds.sel({dim: values})
        out[dim].attrs.update(ax.ds[dim].attrs)
        print(
            f"{ax.name}: {ax.labels.size} -> {target.size} {dim} labels "
            f"({kept} kept, {ax.labels.size - kept} dropped, {added} added as NaN)",
            file=sys.stderr,
        )
        results.append(out)
    return [_write(out, path) for out, path in zip(results, outputs, strict=True)]


def _write(ds, path):
    """Write one output Zarr; the decorator then stamps its provenance.

    A returned Dataset would have the first input's global and variable attrs
    filled into every output, so input 2 could pick up input 1's
    weather_skills_source or aggregation_period. Writing here with core's own
    output preparation, minus that fill, keeps each output's attrs its own.
    """
    import shutil
    import warnings

    from weather_skills_core.decorator import prepare_dataset_output
    from weather_skills_core.units import dequantify_dataset

    ds = prepare_dataset_output(dequantify_dataset(ds), first_ds=None)
    ds.attrs.pop(INPUT_PATH_ATTR, None)
    for name in ds.variables:
        ds[name].encoding = {}
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Consolidated metadata is currently not part")
        ds.to_zarr(path, mode="w", consolidated=True)
    return path


def _pad(ax, values, present, t_start, t_end):
    """Reindex one input onto the axis, NaN where it has no sample."""
    import numpy as np
    import xarray as xr

    src, dim = ax.ds, ax.dim
    target = values.view("int64")
    added = ~present
    for name, var in src.variables.items():
        if dim not in var.dims or name in (dim, ax.bounds, AGGREGATION_COVERAGE_COORD):
            continue
        kind = var.dtype.kind
        if name in src.data_vars:
            if kind in "biu":
                src = src.assign({name: src[name].astype("float64")})
            elif kind not in "fcmM":
                raise UsageError(
                    f"{ax.name}: variable {name!r} on {dim} holds {var.dtype} values, which "
                    "have no missing value for added labels"
                )
        elif kind not in "fcmM":
            raise UsageError(
                f"{ax.name}: coordinate {name!r} on {dim} holds {var.dtype} values, which have "
                f"no missing value for the {int(added.sum())} added labels; remove it first "
                f"(drop --name {name})"
            )
    out = src.reindex({dim: values})

    # Added labels have no samples: coverage 0.
    if AGGREGATION_COVERAGE_COORD in out.coords:
        cov = out[AGGREGATION_COVERAGE_COORD]
        mask = xr.DataArray(added, dims=dim, coords={dim: values})
        filled = cov.where(~mask, 0.0).assign_attrs(cov.attrs)
        out = out.assign_coords({AGGREGATION_COVERAGE_COORD: filled})

    # Bounds for added labels: the input's own pattern, else another dataset's window.
    if ax.bounds is not None:
        starts = np.full(target.size, UNKNOWN, dtype="int64")
        ends = starts.copy()
        _, at, own = np.intersect1d(target, ax.labels, return_indices=True)
        starts[at], ends[at] = ax.starts[own], ax.ends[own]
        mine = ax.windows_for(target[added])
        if mine is not None:
            known = t_start[added] != UNKNOWN
            clash = known & ((mine[0] != t_start[added]) | (mine[1] != t_end[added]))
            if clash.any():
                j = int(np.flatnonzero(clash)[0])
                raise UsageError(
                    f"{ax.name}: its {ax.bounds} give {dim} {_fmt(target[added][j], dim)} a "
                    "different window than another dataset has for it"
                )
            starts[added], ends[added] = mine
        else:
            starts[added], ends[added] = t_start[added], t_end[added]
        if (starts == UNKNOWN).any():
            j = int(np.flatnonzero(starts == UNKNOWN)[0])
            raise UsageError(
                f"{ax.name} has {ax.bounds} and nothing gives the window of added {dim} "
                f"{_fmt(target[j], dim)}; use --reference or --join with a dataset whose "
                "samples cover those labels"
            )
        old = src[ax.bounds].transpose(dim, ...)
        kind = "datetime64[ns]" if dim == "time" else "timedelta64[ns]"
        edges = (old.dims, np.stack([starts, ends], axis=1).view(kind), old.attrs)
        if ax.bounds in out.coords:
            out = out.assign_coords({ax.bounds: edges})
        else:
            out[ax.bounds] = edges
    return out


if __name__ == "__main__":
    align_time()
