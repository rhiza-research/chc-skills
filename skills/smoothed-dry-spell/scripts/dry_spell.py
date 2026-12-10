# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "cftime",
#   "numpy",
#   "pandas",
#   "xarray",
#   "zarr",
# ]
# ///
"""Count smoothed dry-spell days after onset in each rainy season of a daily rainfall Zarr."""

from __future__ import annotations

import re
import sys

from weather_skills_core import Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

# Method (Magadzire et al. 2026):
#   - A day is dry when the mean rainfall over it and the following --window - 1 days is
#     below --threshold mm/day. Smoothing over 10 days ignores a single shower that would
#     end a classic consecutive-dry-days count.
#   - Only days from onset to the season end count. Onset (--onset chc) is the first day
#     whose next 10 days total at least 25 mm and whose following 20 days total at least
#     20 mm (CHC start of growing season); --onset season-start counts from the start.
#   - Dry days in runs of at least --min-length days are dry-spell days.
# One output step per season, labelled by the season's start date.

_CHUNK = 50_000  # cells per chunk


def _month_day(text: str, flag: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d{1,2})-(\d{1,2})", text or "")
    if not m:
        raise UsageError(f"{flag} takes MM-DD, e.g. 10-01; got {text!r}.")
    month, day = int(m.group(1)), int(m.group(2))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        raise UsageError(f"{flag} {text}: not a calendar day.")
    return month, day


def window_sum(rain, starts, length: int):
    """Sum of rain[d : d + length] for each start d; NaN if any day in it is missing."""
    import numpy as np

    zero = np.zeros((1, rain.shape[1]))
    filled = np.concatenate([zero, np.cumsum(np.nan_to_num(rain), axis=0)])
    gaps = np.concatenate([zero, np.cumsum(np.isnan(rain), axis=0)])
    total = filled[starts + length] - filled[starts]
    missing = gaps[starts + length] - gaps[starts]
    return np.where(missing > 0, np.nan, total)


def onset_index(rain, first: int, last: int, rule):
    """Index of the first onset day in [first, last] per cell, or -1.

    ``rain`` is (time, cells); windows may run past ``last`` into later data.
    """
    import numpy as np

    d1, t1, d2, t2 = rule
    days = np.arange(first, last + 1)
    days = days[days + d1 + d2 <= rain.shape[0]]
    if days.size == 0:
        return np.full(rain.shape[1], -1)
    s1 = window_sum(rain, days, d1)
    s2 = window_sum(rain, days + d1, d2)
    with np.errstate(invalid="ignore"):
        hit = (s1 >= t1) & (s2 >= t2)  # NaN compares False
    any_hit = hit.any(axis=0)
    idx = np.where(any_hit, days[np.argmax(hit, axis=0)], -1)
    return idx


def dry_days(rain, first: int, last: int, window: int, threshold: float):
    """(days, cells) dry by the forward mean, and which days had a full window of data.

    A day whose window runs past the data or holds a missing day is not dry.
    """
    import numpy as np

    days = np.arange(first, last + 1)
    full = days + window <= rain.shape[0]
    mean = np.full((len(days), rain.shape[1]), np.nan)
    mean[full] = window_sum(rain, days[full], window) / window
    evaluated = np.isfinite(mean)
    with np.errstate(invalid="ignore"):
        dry = mean < threshold
    return dry, evaluated


def spells(dry, start, min_length: int):
    """Total days in runs >= min_length, number of such runs, and the longest run.

    ``dry`` is (days, cells); days before ``start`` (per cell, day index) are not counted.
    """
    import numpy as np

    ndays, ncells = dry.shape
    active = np.arange(ndays)[:, None] >= start[None, :]
    d = dry & active
    cur = np.zeros(ncells, dtype=int)
    total = np.zeros(ncells, dtype=int)
    count = np.zeros(ncells, dtype=int)
    longest = np.zeros(ncells, dtype=int)
    for k in range(ndays + 1):
        now = d[k] if k < ndays else np.zeros(ncells, dtype=bool)
        ended = ~now & (cur > 0)
        qual = ended & (cur >= min_length)
        total += np.where(qual, cur, 0)
        count += qual
        longest = np.maximum(longest, np.where(ended, cur, 0))
        cur = np.where(now, cur + 1, 0)
    return total, count, longest


def _daily_mm(ds, name):
    """The variable as float mm/day on a gap-filled daily time axis."""
    import numpy as np
    import pandas as pd

    da = ds[name]
    units = getattr(getattr(da, "pint", None), "units", None)
    if units is not None:
        try:
            da = da.pint.to("mm / day").pint.dequantify()
        except Exception:  # noqa: BLE001 - pint raises DimensionalityError for amounts
            try:
                da = da.pint.to("mm").pint.dequantify()  # daily totals: mm per day
            except Exception:  # noqa: BLE001
                raise UsageError(
                    f"{name!r} is in {units}; smoothed-dry-spell needs daily rainfall in mm/day "
                    "or daily totals in mm."
                ) from None
    times = pd.DatetimeIndex(da["time"].values)
    days = times.normalize()
    if days.has_duplicates:
        raise UsageError("the input has more than one value per day; aggregate it to daily first.")
    da = da.assign_coords(time=days.values)
    full = pd.date_range(days[0], days[-1], freq="D")
    if len(full) > len(days) * 1.5 and len(days) > 2:
        step = np.median(np.diff(days.values).astype("timedelta64[D]").astype(int))
        if step > 1:
            raise UsageError("smoothed-dry-spell needs daily rainfall; the input is not daily.")
    return da.reindex(time=full.values).astype("float64"), full


@weather_skill(name="smoothed-dry-spell", version=_SKILL_VERSION)
@weather_skill.argument(
    "-i", "--input", type=Dataset("any"), required=True, help="Daily rainfall Zarr."
)
@weather_skill.argument("--variable", "-v", help="Rainfall variable. Default: precip.")
@weather_skill.argument(
    "--season-start", required=True, help="First day of the season, MM-DD (e.g. 10-01)."
)
@weather_skill.argument(
    "--season-end", required=True, help="Last day of the season, MM-DD (e.g. 04-30)."
)
@weather_skill.argument(
    "--onset",
    choices=["chc", "season-start"],
    default="chc",
    help="Count from the CHC onset (default) or from the season start.",
)
@weather_skill.argument(
    "--window", type=int, default=10, help="Forward smoothing window in days. Default: 10."
)
@weather_skill.argument(
    "--threshold",
    type=float,
    default=1.0,
    help="A day is dry when the window's mean is below this, mm/day. Default: 1.",
)
@weather_skill.argument(
    "--min-length", type=int, default=10, help="Shortest dry spell counted, days. Default: 10."
)
def smoothed_dry_spell(
    ds,
    output,
    variable,
    season_start,
    season_end,
    onset,
    window,
    threshold,
    min_length,
    **kwargs,
):
    """Count smoothed dry-spell days after onset in each rainy season of a daily rainfall Zarr."""
    import numpy as np
    import pandas as pd
    import xarray as xr

    if "time" not in ds.dims:
        raise UsageError("the input has no time dim.")
    if window < 1 or min_length < 1:
        raise UsageError("--window and --min-length must be >= 1.")
    if threshold <= 0:
        raise UsageError("--threshold must be > 0.")
    sm, sd = _month_day(season_start, "--season-start")
    em, ed = _month_day(season_end, "--season-end")
    if isinstance(variable, list):
        if len(variable) > 1:
            raise UsageError("pass one --variable.")
        variable = variable[0] if variable else None
    name = variable or ("precip" if "precip" in ds.data_vars else None)
    if name is None or name not in ds.data_vars or "time" not in ds[name].dims:
        timed = [v for v in ds.data_vars if "time" in ds[v].dims]
        raise UsageError(f"pick the rainfall variable with --variable; time variables: {timed}.")

    da, days = _daily_mm(ds, name)
    da = da.transpose("time", ...)
    space_dims = da.dims[1:]
    shape = da.shape[1:]
    rain = da.values.reshape(len(days), -1)
    crosses = (em, ed) < (sm, sd)

    seasons = []
    for year in range(days[0].year - 1, days[-1].year + 1):
        try:
            start = pd.Timestamp(year, sm, sd)
            end = pd.Timestamp(year + 1 if crosses else year, em, ed)
        except ValueError as exc:
            raise UsageError(f"season day out of range: {exc}") from None
        if start < days[0] or start > days[-1]:
            continue
        seasons.append((start, end))
    if not seasons:
        raise UsageError(
            f"no season starting {season_start} falls inside the data "
            f"({days[0]:%Y-%m-%d}..{days[-1]:%Y-%m-%d})."
        )

    onset_rule = (10, 25.0, 20, 20.0)
    n_s, n_c = len(seasons), rain.shape[1]
    total = np.full((n_s, n_c), np.nan, dtype="float32")
    count = np.full((n_s, n_c), np.nan, dtype="float32")
    longest = np.full((n_s, n_c), np.nan, dtype="float32")
    onset_day = np.full((n_s, n_c), np.nan, dtype="float32")
    evaluated = np.zeros((n_s, n_c), dtype="float32")
    partial = []
    for s, (start, end) in enumerate(seasons):
        first = days.get_loc(start)
        last = min(days.get_loc(end) if end <= days[-1] else len(days) - 1, len(days) - 1)
        if end > days[-1] or last + window > len(days):
            partial.append(start)
        for c0 in range(0, n_c, _CHUNK):
            r = rain[:, c0 : c0 + _CHUNK]
            dry, ev = dry_days(r, first, last, window, threshold)
            if onset == "chc":
                idx = onset_index(r, first, last, onset_rule)
                begin = np.where(idx >= 0, idx - first, dry.shape[0])
            else:
                idx = np.full(r.shape[1], first)
                begin = np.zeros(r.shape[1], dtype=int)
            t, k, lo = spells(dry, begin, min_length)
            has = idx >= 0
            no_data = ~np.isfinite(r[first : last + 1]).any(axis=0)
            sl = slice(c0, c0 + r.shape[1])
            total[s, sl] = np.where(has, t, np.nan)
            count[s, sl] = np.where(has, k, np.nan)
            longest[s, sl] = np.where(has, lo, np.nan)
            onset_day[s, sl] = np.where(has, idx - first, np.nan)
            active = np.arange(ev.shape[0])[:, None] >= begin[None, :]
            evaluated[s, sl] = np.sum(ev & active, axis=0)
            for arr in (total, count, longest, onset_day):
                arr[s, sl] = np.where(no_data, np.nan, arr[s, sl])

    starts = np.array([s for s, _e in seasons], dtype="datetime64[ns]")
    bounds = np.array([[s, e + pd.Timedelta(days=1)] for s, e in seasons], dtype="datetime64[ns]")
    coords = {d: da[d] for d in space_dims if d in da.coords}
    dims = ("time", *space_dims)

    def _var(arr, long_name, units):
        return xr.DataArray(
            arr.reshape((n_s, *shape)),
            dims=dims,
            coords=coords,
            attrs={"long_name": long_name, "units": units},
        )

    out = xr.Dataset(
        {
            "dry_spell_days": _var(
                total, f"days in smoothed dry spells of at least {min_length} days", "day"
            ),
            "dry_spell_count": _var(
                count, f"smoothed dry spells of at least {min_length} days", "1"
            ),
            "longest_dry_spell": _var(longest, "longest run of smoothed dry days", "day"),
            "onset_day": _var(
                onset_day,
                "days from the season start to onset (NaN: no onset)"
                if onset == "chc"
                else "days from the season start (0)",
                "day",
            ),
            "evaluated_days": _var(
                evaluated, "days from onset with a full smoothing window of data", "day"
            ),
        },
        coords={"time": starts, **coords},
    )
    out = out.assign_coords(time_bounds=(("time", "nv"), bounds))
    out["time"].attrs.update(standard_name="time", long_name="season start", bounds="time_bounds")
    out.attrs.update(
        dry_spell_definition=(
            f"day dry when the {window}-day forward mean is below {threshold:g} mm/day; "
            f"spells of at least {min_length} days from "
            + (
                "CHC onset (25 mm in 10 days, then 20 mm in 20 days)"
                if onset == "chc"
                else "the season start"
            )
        ),
        season=f"{season_start} to {season_end}",
        source_variable=name,
    )
    if partial:
        out.attrs["partial_seasons"] = " ".join(f"{p:%Y-%m-%d}" for p in partial)
        print(
            f"  season(s) starting {', '.join(f'{p:%Y-%m-%d}' for p in partial)} run past the "
            "data (or lack the smoothing window at the end); counted so far",
            file=sys.stderr,
        )
    print(
        f"{name}: {len(seasons)} season(s) {season_start}..{season_end}, onset {onset}, "
        f"{window}-day mean < {threshold:g} mm/day, spells >= {min_length} days",
        file=sys.stderr,
    )
    return out


if __name__ == "__main__":
    smoothed_dry_spell()
