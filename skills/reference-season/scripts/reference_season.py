# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "numpy",
#   "xarray",
# ]
# ///
"""Move each time label by whole calendar years onto one shared reference season."""

from __future__ import annotations

import datetime as _dt
import sys

from weather_skills_core import DataError, Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

_STANDARD_CALENDARS = {"standard", "gregorian", "proleptic_gregorian"}
_STEP_DIMS = ("step", "prediction_timedelta", "lead_time")
_MAX_CELL_DAYS = 366


def parse_season_start(value):
    """``MM-DD`` → (month, day). 29 Feb and malformed values raise UsageError."""
    parts = str(value).strip().split("-")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        raise UsageError(f"--season-start {value!r} must be MM-DD, e.g. 08-01")
    month, day = int(parts[0]), int(parts[1])
    if (month, day) == (2, 29):
        raise UsageError("--season-start 02-29 is not allowed: pick 02-28 or 03-01")
    try:
        _dt.date(2001, month, day)
    except ValueError:
        raise UsageError(f"--season-start {value!r} is not a valid month-day") from None
    return month, day


def default_reference_year(month):
    """The year a reference season starting in ``month`` begins in, so it holds Feb 2000."""
    return 2000 if month <= 2 else 1999


def season_year(t, month, day):
    """Year of the season ``t`` falls in: dates on or after the season start belong to its year."""
    return t.year if (t.month, t.day) >= (month, day) else t.year - 1


def _is_leap(year):
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def shift_years(t, years, feb29):
    """``t`` moved by whole calendar years, keeping month, day and time of day.

    29 Feb landing in a non-leap year: ``feb29="feb28"`` maps it to 28 Feb; any
    other mode returns None (the caller drops or refuses it).
    """
    target = t.year + years
    if t.month == 2 and t.day == 29 and not _is_leap(target):
        return t.replace(year=target, day=28) if feb29 == "feb28" else None
    return t.replace(year=target)


def _to_datetimes(values, dim):
    """Time labels → list of ``datetime.datetime``; non-standard calendars raise UsageError."""
    import numpy as np

    values = np.asarray(values)
    if values.dtype.kind == "M":
        if np.isnat(values).any():
            raise UsageError(f"{dim!r} holds a missing (NaT) date")
        return [v.item() for v in values.astype("datetime64[us]").ravel()]
    if values.dtype == object and values.size:
        calendars = {getattr(v, "calendar", None) for v in values.ravel()}
        if calendars <= _STANDARD_CALENDARS:
            return [
                _dt.datetime(v.year, v.month, v.day, v.hour, v.minute, v.second, v.microsecond)  # noqa: DTZ001 (naive UTC labels)
                for v in values.ravel()
            ]
        bad = sorted(str(c) for c in calendars - _STANDARD_CALENDARS)
        raise UsageError(
            f"{dim!r} uses the {', '.join(bad)} calendar; calendar years only line up on the "
            "standard calendar. Run convert-calendar first"
        )
    raise UsageError(f"{dim!r} must hold dates; got dtype {values.dtype}")


def _to_datetime64(dates):
    import numpy as np

    return np.array([np.datetime64(d, "ns") for d in dates], dtype="datetime64[ns]")


def _bounds_name(ds, dim):
    name = ds[dim].attrs.get("bounds")
    if isinstance(name, str) and name in ds.variables:
        return name
    fallback = f"{dim}_bounds"
    return fallback if fallback in ds.variables else None


def _check_cell_lengths(ds, dim, bounds):
    """Refuse cells longer than a year: they cannot sit inside one reference season."""
    from weather_skills_core.units import (
        AGGREGATION_PERIOD_ATTR,
        DATA_INTERVAL_ATTR,
        parse_aggregation_period,
    )

    longest = None
    if bounds is not None:
        lengths = [(e - s).total_seconds() / 86400 for s, e in bounds]
        longest = max(lengths, default=0.0)
    for name in ds.data_vars:
        for attr in (AGGREGATION_PERIOD_ATTR, DATA_INTERVAL_ATTR):
            val = ds[name].attrs.get(attr)
            if isinstance(val, str) and val.strip():
                try:
                    days = float(parse_aggregation_period(val).to("day").magnitude)
                except UsageError:
                    continue
                longest = days if longest is None else max(longest, days)
    if longest is not None and longest > _MAX_CELL_DAYS:
        raise UsageError(
            f"{dim!r} cells are up to {longest:g} days long; a reference season holds cells "
            f"of at most {_MAX_CELL_DAYS} days"
        )


def _map_part(part, dim, bname, offset, feb29):
    """Map one season's labels (and bounds). Returns (dataset, dropped source dates)."""
    import numpy as np

    labels = _to_datetimes(part[dim].values, dim)
    if bname is not None:
        pairs = _to_datetimes(part[bname].values, bname)
        starts, ends = pairs[0::2], pairs[1::2]
    else:
        starts, ends = labels, None

    keep, new_labels, new_bounds, dropped = [], [], [], []
    for i, (label, start) in enumerate(zip(labels, starts, strict=True)):
        new_start = shift_years(start, offset, feb29)
        if new_start is None:
            dropped.append(start)
            continue
        keep.append(i)
        # The label keeps its place inside the cell; with no bounds it is the start.
        new_labels.append(new_start + (label - start))
        if ends is not None:
            new_bounds.append((new_start, new_start + (ends[i] - start)))
    if dropped and feb29 == "error":
        return None, dropped

    out = part.isel({dim: keep})
    source = out[dim].values
    out = out.assign_coords({dim: (dim, _to_datetime64(new_labels))})
    out = out.assign_coords(source_time=(dim, source))
    if bname is not None:
        bound_dims = part[bname].dims
        arr = _to_datetime64([d for pair in new_bounds for d in pair]).reshape(len(keep), 2)
        out = out.drop_vars(bname).assign_coords({f"{dim}_bounds": (bound_dims, arr)})
    mapped = out[dim].values
    if mapped.size > 1 and not (np.diff(mapped.astype("int64")) > 0).all():
        raise UsageError(
            f"mapped {dim!r} labels are not unique and strictly increasing "
            "(input unsorted, duplicate dates, or --feb29 feb28 landing on an existing "
            "28 Feb); sort the input or use --feb29 drop"
        )
    return out, dropped


def remap_dataset(ds, *, month, day, ref_year, stack, dim, feb29, season_start):
    """Map one dataset onto the reference season.

    Returns (mapped dataset, the dequantified input, stdout lines).
    """
    import numpy as np
    import xarray as xr
    from weather_skills_core.units import dequantify_dataset

    for step in _STEP_DIMS:
        if step in ds.dims and ds.sizes[step] > 1:
            raise UsageError(
                f"input has a {step!r} dim with {ds.sizes[step]} leads; put forecasts on valid "
                "dates first with step-to-time"
            )
    if dim not in ds.variables:
        raise UsageError(f"no {dim!r} in the input; pass --time-dim (dims: {list(ds.dims)})")
    if ds[dim].attrs.get("standard_name") == "forecast_reference_time":
        raise UsageError(
            f"{dim!r} holds forecast inits (forecast_reference_time); put the forecast on "
            "valid dates first with step-to-time"
        )
    if dim not in ds.dims:
        raise UsageError(f"{dim!r} is not a dimension of the input (dims: {list(ds.dims)})")
    if ds.sizes[dim] == 0:
        raise DataError(f"input {dim!r} axis is empty")

    ds = dequantify_dataset(ds)
    labels = _to_datetimes(ds[dim].values, dim)
    bname = _bounds_name(ds, dim)
    bounds = None
    if bname is not None:
        if ds[bname].ndim != 2 or ds[bname].shape[-1] != 2 or ds[bname].dims[0] != dim:
            raise UsageError(f"{bname!r} must have shape ({dim}, 2) start/end")
        flat = _to_datetimes(ds[bname].values, bname)
        bounds = list(zip(flat[0::2], flat[1::2], strict=True))
    _check_cell_lengths(ds, dim, bounds)

    starts = [b[0] for b in bounds] if bounds is not None else labels
    years = np.array([season_year(t, month, day) for t in starts])
    found = sorted(set(years.tolist()))
    if len(found) > 1 and not stack:
        raise UsageError(
            f"input spans {len(found)} seasons starting {season_start} "
            f"({', '.join(map(str, found))}); pass --stack or select one season first"
        )

    parts, dropped_all, lines = [], [], []
    for year in found:
        part = ds.isel({dim: np.flatnonzero(years == year)})
        mapped, dropped = _map_part(part, dim, bname, ref_year - year, feb29)
        if mapped is None:
            listed = ", ".join(d.date().isoformat() for d in dropped)
            raise UsageError(
                f"29 Feb source dates ({listed}) have no day in reference year "
                f"{ref_year + (1 if (2, 29) < (month, day) else 0)}'s February; "
                "pass --feb29 drop or --feb29 feb28, or a leap --reference-year"
            )
        dropped_all += dropped
        if mapped.sizes[dim] == 0:
            continue
        first_src = _to_datetimes(mapped["source_time"].values[:1], dim)[0]
        first_new = _to_datetimes(mapped[dim].values[:1], dim)[0]
        lines.append(f"{year}: {first_src.date().isoformat()} -> {first_new.date().isoformat()}")
        parts.append((year, mapped))
    if dropped_all:
        listed = ", ".join(d.date().isoformat() for d in dropped_all)
        print(f"dropped 29 Feb source dates: {listed}", file=sys.stderr)

    bounds_out = f"{dim}_bounds" if bname is not None else None
    if not parts:
        out = ds.isel({dim: []}).assign_coords({dim: (dim, np.array([], dtype="datetime64[ns]"))})
        out = out.assign_coords(
            source_time=(dim, np.array([], dtype="datetime64[ns]")),
            season_year=(dim, np.array([], dtype=int)),
        )
        if bname is not None:
            out = out.drop_vars(bname).assign_coords(
                {bounds_out: (ds[bname].dims, np.empty((0, 2), dtype="datetime64[ns]"))}
            )
    elif not stack:
        year, out = parts[0]
        out = out.assign_coords(season_year=(dim, np.full(out.sizes[dim], year, dtype=int)))
    else:
        pieces = [p.expand_dims(season_year=[y]) for y, p in parts]
        if bounds_out is not None:
            pieces = [p.reset_coords(bounds_out) for p in pieces]
        out = xr.concat(
            pieces,
            dim="season_year",
            join="outer",
            data_vars="all",
            coords="different",
            compat="equals",
        )
        out = out.sortby(dim)
        if bounds_out is not None:
            out = _collapse_bounds(out, dim, bounds_out)
        out["season_year"] = out["season_year"].astype(int)

    out[dim].attrs = {"standard_name": "time", "axis": "T", "reference_season": "true"}
    if bounds_out is not None and bounds_out in out.variables and out[bounds_out].ndim == 2:
        out[dim].attrs["bounds"] = bounds_out
    out["source_time"].attrs = {"long_name": "original date before the reference-season shift"}
    out["season_year"].attrs = {"long_name": f"year the season starting {season_start} began"}
    end = _dt.date(ref_year + 1, month, day)
    out.attrs.update(
        reference_season_start=f"{month:02d}-{day:02d}",
        reference_year=int(ref_year),
        reference_season_end=end.isoformat(),
    )
    return out, ds, lines


def _write(out, path, src):
    """Write one output built from its own input ``src`` only.

    The decorator, given several outputs, fills attrs missing on each from the
    first input; writing here keeps each output's attrs to its own input. The
    decorator still stamps the provenance on the returned path.
    """
    import shutil
    import warnings

    from weather_skills_core.decorator import INPUT_PATH_ATTR, prepare_dataset_output

    out = prepare_dataset_output(out, first_ds=src)
    out.attrs.pop(INPUT_PATH_ATTR, None)
    for name in out.variables:
        out[name].encoding = {}
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Consolidated metadata is currently not part")
            out.to_zarr(path, mode="w", consolidated=True)
    except Exception:
        if path.exists():
            shutil.rmtree(path)
        raise
    return path


@weather_skill(name="reference-season", version=_SKILL_VERSION)
@weather_skill.argument(
    "-i",
    "--input",
    type=Dataset("any"),
    action="append",
    required=True,
    dest="ds",
    help="Zarr with a time axis of dates (gridded, station or area mean). Repeat with one "
    "-o per -i to process several, paired in order.",
)
@weather_skill.argument(
    "--season-start",
    required=True,
    help="First day of each season, MM-DD (02-29 not allowed). Dates on or after it "
    "belong to that year's season.",
)
@weather_skill.argument(
    "--reference-year",
    type=int,
    help="Year the reference season starts in. Default: 1999 for a season starting "
    "March-December, 2000 for January-February, so the season holds 29 Feb 2000.",
)
@weather_skill.argument(
    "--stack",
    action="store_true",
    help="Allow several seasons per input: each output gets a leading season_year dim, all "
    "seasons on one shared reference time axis (missing cells NaN).",
)
@weather_skill.argument("--time-dim", default="time", help="Axis to remap (default: time).")
@weather_skill.argument(
    "--feb29",
    choices=["error", "drop", "feb28"],
    default="error",
    help="29 Feb source dates when the reference February has 28 days (only with an "
    "explicit non-leap --reference-year): error (default), drop, or map to 28 Feb.",
)
def reference_season(ds, output, season_start, reference_year, stack, time_dim, feb29, **kwargs):
    """Move each time label of a weather-skills Zarr by whole calendar years onto one shared
    reference season, so several years (analog years, climatology, the observed current
    year, forecast valid dates) plot on one date axis without wrapping at New Year or
    shifting in leap years. Repeat -i/-o in pairs to process several Zarrs in one run."""
    from pathlib import Path

    from weather_skills_core.decorator import INPUT_PATH_ATTR

    datasets = ds if isinstance(ds, list) else [ds]
    outputs = output if isinstance(output, list) else [output] if output is not None else []
    if len(outputs) != len(datasets):
        raise UsageError(
            f"got {len(datasets)} --input and {len(outputs)} --output; pass one -o per -i, "
            "in the same order"
        )
    names = [str(d.attrs.get(INPUT_PATH_ATTR, f"input {n + 1}")) for n, d in enumerate(datasets)]
    resolved = [Path(p).resolve() for p in outputs]
    if len(set(resolved)) != len(resolved):
        raise UsageError("each --output must be a different path")
    clash = {Path(n).resolve() for n in names} & set(resolved)
    if clash:
        raise UsageError(f"--output {min(map(str, clash))} is also an --input; pass a new path")

    month, day = parse_season_start(season_start)
    ref_year = default_reference_year(month) if reference_year is None else reference_year
    dim = time_dim or "time"

    # Map everything first, so a refused input writes nothing.
    results = []
    for name, one in zip(names, datasets, strict=True):
        try:
            results.append(
                remap_dataset(
                    one,
                    month=month,
                    day=day,
                    ref_year=ref_year,
                    stack=stack,
                    dim=dim,
                    feb29=feb29,
                    season_start=season_start,
                )
            )
        except (UsageError, DataError) as exc:
            if len(datasets) == 1:
                raise
            raise type(exc)(f"{name}: {exc}") from None

    written = []
    for name, (out, src, lines), path in zip(names, results, outputs, strict=True):
        for line in lines:
            print(f"{name}: {line}" if len(datasets) > 1 else line)
        written.append(_write(out, Path(path), src))
    return written


def _collapse_bounds(out, dim, name):
    """Stacked bounds → one ``(time, nv)`` set when every season agrees, else per season."""
    import numpy as np

    arr = out[name].values  # (season_year, time, nv)
    merged = np.full(arr.shape[1:], np.datetime64("NaT", "ns"))
    agree = True
    for row in arr:
        have = ~np.isnat(row[:, 0])
        clash = have & ~np.isnat(merged[:, 0]) & (merged != row).any(axis=1)
        if clash.any():
            agree = False
            break
        merged[have] = row[have]
    if agree:
        return out.drop_vars(name).assign_coords({name: ((dim, out[name].dims[-1]), merged)})
    print(
        f"seasons give different cell ends for the same mapped start; {name} kept per season_year",
        file=sys.stderr,
    )
    return out.set_coords(name)


if __name__ == "__main__":
    reference_season()
