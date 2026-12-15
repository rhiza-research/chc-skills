# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.1.1",
#   "cftime",
#   "numpy",
#   "pandas",
#   "xarray",
#   "zarr",
# ]
# ///
"""Screen past dates for analogs of an init date: climate indices first, then recent rainfall.

The cheap first stages of an analog search. The candidates are the dates within
--window-days of the init's calendar day in every history year. Two screens cut them down:

1. Indices (per year). Each index (RONI, the west and east IOD box means, ...) is averaged
   over --index-days before the date, minus a linear trend in year when --detrend, and
   standardized over the history years. Indices whose target value is strong
   (|z| >= --strong) rank the years by RMS distance in z; the --keep-years closest stay.
   With no strong index every year stays.
2. Rainfall (per date). The mean rate over the --rain-days before each date, square-rooted,
   standardized cell by cell against its source's own climatology (the candidate dates of
   every history year), put on the first source's grid, and compared with the target by
   latitude-weighted RMS distance. A date takes the first --rain source that covers its
   whole look-back. Only rain before the date is used.

The closest dates are kept, at most --max-per-year per year and --min-sep-days apart.
Dates within --holdout-days of the init are never candidates, so a hindcast never sees
its own season.
"""

# Source -> output:
# - Inputs: --index Zarrs (variables with a time dim only; e.g. iod-enso-fetch --format data,
#   iod-mode-index output) and --rain gridded daily Zarrs (time, latitude, longitude).
# - Output dims `year` (index screen) and `candidate` (rain screen); see SKILL.md.
# - stdout: the kept years (or dates, --emit dates; or JSON).

from __future__ import annotations

import json
import sys

from weather_skills_core import DataError, Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.0"

_LAT_NAMES = ("latitude", "lat")
_LON_NAMES = ("longitude", "lon")


# --- dates ---------------------------------------------------------------------


def _parse_years(text):
    """'1981-2022', '1997,2015' or a mix -> sorted unique years."""
    years = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        first, _, last = part.partition("-")
        try:
            first, last = int(first), int(last or first)
        except ValueError:
            raise UsageError(
                f"--years takes years and ranges like 1981-2022,1997; got {text!r}"
            ) from None
        if last < first:
            raise UsageError(f"--years range {part!r} is reversed")
        years.update(range(first, last + 1))
    if not years:
        raise UsageError("--years is empty")
    return sorted(years)


def _in_year(day, year):
    """``day``'s month and day in ``year``; Feb 29 -> Feb 28."""
    import calendar

    import pandas as pd

    d = day.day
    if day.month == 2 and d == 29 and not calendar.isleap(year):
        d = 28
    return pd.Timestamp(year=year, month=day.month, day=d)


# --- indices -------------------------------------------------------------------


def _index_series(datasets, wanted):
    """{name: pd.Series} of every time-only variable (or just ``wanted``) in the inputs."""
    import pandas as pd
    from weather_skills_core.units import dequantify_dataset

    series, units = {}, {}
    for ds in datasets:
        ds = dequantify_dataset(ds)
        for name, da in ds.data_vars.items():
            if da.dims != ("time",) or (wanted and name not in wanted):
                continue
            # A value is known only once its period ends: date it by its time_bounds end
            # (RONI's JAS is labelled Aug 1 but ends Oct 1).
            bounds = ds["time"].attrs.get("bounds")
            if bounds in ds.variables:
                stamps = pd.DatetimeIndex(ds[bounds].values[:, -1])
            else:
                stamps = pd.DatetimeIndex(da["time"].values)
            s = pd.Series(da.values.astype(float), index=stamps)
            s = s[~s.index.duplicated(keep="last")].sort_index().dropna()
            if name in series:  # same index in several inputs: later inputs fill gaps
                s = series[name].combine_first(s)
            series[name] = s
            units[name] = da.attrs.get("units", "")
    missing = [w for w in wanted or () if w not in series]
    if missing:
        raise UsageError(
            f"--index-variable {', '.join(missing)} is not a time-only variable in the "
            f"--index inputs; found: {', '.join(series) or 'none'}"
        )
    if not series:
        raise UsageError("the --index inputs hold no variable with only a time dim")
    return series, units


def _state(s, day, days, max_age):
    """Mean over [day - days, day - 1]; else the latest value within max_age days before."""
    import numpy as np
    import pandas as pd

    lo = day - pd.Timedelta(days=days)
    window = s[(s.index >= lo) & (s.index < day)]
    if len(window):
        return float(window.mean())
    older = s[(s.index >= lo - pd.Timedelta(days=max_age)) & (s.index < day)]
    return float(older.iloc[-1]) if len(older) else np.nan


def _index_screen(series, init, years, days, max_age, detrend, strong, keep_years):
    """Per-year z-scores, distances and the kept years."""
    import numpy as np

    names = list(series)
    hist = np.array(
        [[_state(series[n], _in_year(init, y), days, max_age) for n in names] for y in years]
    )
    target = np.array([_state(series[n], init, days, max_age) for n in names])
    yrs = np.asarray(years, dtype=float)
    z_hist = np.full_like(hist, np.nan)
    z_target = np.full(len(names), np.nan)
    for j, name in enumerate(names):
        ok = np.isfinite(hist[:, j])
        if ok.sum() < 3:
            print(f"Index {name}: fewer than 3 history years with data; not used.", file=sys.stderr)
            continue
        x, t = hist[:, j].copy(), target[j]
        if detrend:
            slope, icept = np.polyfit(yrs[ok], x[ok], 1)
            x = x - (slope * yrs + icept)
            t = t - (slope * init.year + icept)
        mean, std = np.nanmean(x[ok]), np.nanstd(x[ok], ddof=1)
        if not std > 0:
            continue
        z_hist[:, j] = (x - mean) / std
        z_target[j] = (t - mean) / std
    used = [j for j in range(len(names)) if np.isfinite(z_target[j]) and abs(z_target[j]) >= strong]
    for j, name in enumerate(names):
        if not np.isfinite(z_target[j]):
            print(f"Index {name}: no value before the init; not used.", file=sys.stderr)
    dist = np.full(len(years), np.nan)
    if used:
        diff = z_hist[:, used] - z_target[used]
        dist = np.sqrt(np.mean(diff**2, axis=1))  # NaN where a used index lacks the year
        lacking = [y for y, d in zip(years, dist, strict=True) if not np.isfinite(d)]
        if lacking:
            print(
                f"Years without every strong index, dropped: {', '.join(map(str, lacking))}",
                file=sys.stderr,
            )
        order = np.argsort(np.where(np.isfinite(dist), dist, np.inf), kind="stable")
        finite = [i for i in order if np.isfinite(dist[i])]
        keep = set(finite[:keep_years])
        if len(finite) > keep_years:  # keep ties with the last kept year
            edge = dist[finite[keep_years - 1]]
            keep |= {i for i in finite if dist[i] == edge}
        kept = np.array([i in keep for i in range(len(years))])
    else:
        kept = np.ones(len(years), dtype=bool)
    return {
        "names": names,
        "hist": hist,
        "target": target,
        "z_hist": z_hist,
        "z_target": z_target,
        "used": [names[j] for j in used],
        "distance": dist,
        "kept": kept,
    }


# --- rainfall ------------------------------------------------------------------


def _rain_source(ds, variable):
    """(DataArray (time, latitude, longitude) as float, units) for one --rain input."""
    from weather_skills_core.units import dequantify_dataset

    ds = dequantify_dataset(ds)
    gridded = [n for n, da in ds.data_vars.items() if "time" in da.dims and da.ndim == 3]
    if variable:
        if variable not in ds.data_vars:
            raise UsageError(
                f"--rain-variable {variable!r} is not in a --rain input; it has "
                f"{', '.join(ds.data_vars)}"
            )
        name = variable
    elif len(gridded) == 1:
        name = gridded[0]
    else:
        raise UsageError(
            f"a --rain input has {len(gridded)} (time, lat, lon) variables "
            f"({', '.join(gridded) or 'none'}); pass --rain-variable"
        )
    da = ds[name]
    lat = next((n for n in _LAT_NAMES if n in da.dims), None)
    lon = next((n for n in _LON_NAMES if n in da.dims), None)
    if lat is None or lon is None:
        raise UsageError(f"--rain variable {name!r} needs latitude and longitude dims")
    da = da.rename({lat: "latitude", lon: "longitude"}).transpose("time", "latitude", "longitude")
    da = da.assign_coords(time=da["time"].to_index().normalize())
    da = da.isel(time=~da["time"].to_index().duplicated())
    return da.astype("float32").load(), da.attrs.get("units", "")


def _lookback(da, dates, days):
    """{date: mean field over [date - days, date - 1]} for dates whose days are all present."""
    import numpy as np
    import pandas as pd

    pos = {t: i for i, t in enumerate(da["time"].to_index())}
    values = da.values
    out = {}
    for d in dates:
        idx = [pos.get(d - pd.Timedelta(days=k)) for k in range(days, 0, -1)]
        if None in idx:
            continue
        block = values[idx]
        if np.isnan(block).all(axis=0).all():
            continue
        out[d] = np.nanmean(block, axis=0) if np.isnan(block).any() else block.mean(axis=0)
    return out


def _rain_screen(sources, init, dates_by_year, days, holdout):
    """Rain distance of every candidate date to the target, each source on its own climatology."""
    import numpy as np
    import xarray as xr

    grid = sources[0]
    lats, lons = grid["latitude"].values, grid["longitude"].values
    all_dates = sorted({d for ds in dates_by_year.values() for d in ds})
    owner, z_fields, source_of = {}, {}, {}
    target_z = None
    for k, da in enumerate(sources):
        fields = _lookback(da, all_dates + [init], days)
        mine = [d for d in all_dates if d in fields and d not in owner]
        clim_dates = [d for d in fields if d != init and abs((d - init).days) >= holdout]
        if len(clim_dates) < 10:
            print(
                f"--rain input {k + 1}: {len(clim_dates)} climatology dates; skipped.",
                file=sys.stderr,
            )
            continue
        stack = np.sqrt(np.clip(np.stack([fields[d] for d in clim_dates]), 0, None))
        mean = np.nanmean(stack, axis=0)
        std = np.nanstd(stack, axis=0, ddof=1)
        std = np.where(std > 0, std, np.nan)

        def z(field, mean=mean, std=std, da=da):
            zz = (np.sqrt(np.clip(field, 0, None)) - mean) / std
            if da is grid:
                return zz
            zz = xr.DataArray(
                zz,
                dims=("latitude", "longitude"),
                coords={"latitude": da["latitude"].values, "longitude": da["longitude"].values},
            )
            return zz.interp(latitude=lats, longitude=lons).values

        for d in mine:
            owner[d] = k
            z_fields[d] = z(fields[d])
            source_of[d] = k + 1
        if target_z is None and init in fields:
            target_z = z(fields[init])
            target_source = k + 1
    if target_z is None:
        raise DataError(
            f"no --rain input covers the {days} days before {init:%Y-%m-%d}; fetch rainfall "
            "up to the day before the init"
        )
    w = np.broadcast_to(np.cos(np.deg2rad(lats))[:, None], target_z.shape)
    dist = {}
    for d, zz in z_fields.items():
        ok = np.isfinite(zz) & np.isfinite(target_z)
        if ok.sum() == 0:
            continue
        dist[d] = float(np.sqrt(np.sum(w[ok] * (zz[ok] - target_z[ok]) ** 2) / np.sum(w[ok])))
    lacking = sorted({y for y, ds in dates_by_year.items() if not any(d in dist for d in ds)})
    if lacking:
        print(
            f"Years with no rainfall for any candidate date: {', '.join(map(str, lacking))}",
            file=sys.stderr,
        )
    return dist, source_of, target_source


def _select(dist, year_of, keep, max_per_year, min_sep_days):
    """Closest dates first, at most max_per_year per year and min_sep_days apart."""
    chosen, per_year = [], {}
    for d in sorted(dist, key=lambda d: (dist[d], d)):
        y = year_of[d]
        if per_year.get(y, 0) >= max_per_year:
            continue
        if any(abs((d - c).days) < min_sep_days for c in chosen):
            continue
        chosen.append(d)
        per_year[y] = per_year.get(y, 0) + 1
        if len(chosen) == keep:
            break
    return chosen


# --- skill ---------------------------------------------------------------------


@weather_skill(name="analog-screen", version=_SKILL_VERSION)
@weather_skill.argument("--date", required=True, help="Init date to find analogs for.")
@weather_skill.argument(
    "--index",
    type=Dataset("any"),
    action="append",
    help="Zarr of climate-index time series (time-only variables); repeat for several.",
)
@weather_skill.argument(
    "--index-variable",
    action="append",
    help="Use only this index variable (repeatable). Default: every time-only variable.",
)
@weather_skill.argument(
    "--rain",
    type=Dataset("any"),
    action="append",
    help="Gridded daily rainfall Zarr (time, lat, lon); repeat, preferred source first.",
)
@weather_skill.argument("--rain-variable", help="Rainfall variable when an input has several.")
@weather_skill.argument(
    "--years", help="History years, e.g. 1981-2022. Default: every year the inputs reach."
)
@weather_skill.argument(
    "--window-days",
    type=int,
    default=21,
    help="Candidates within this many days of the init's calendar day (default 21).",
)
@weather_skill.argument(
    "--index-days", type=int, default=30, help="Index look-back in days (default 30)."
)
@weather_skill.argument(
    "--index-max-age",
    type=int,
    default=62,
    help="With no index value in the look-back, use the latest one up to this many days "
    "older (monthly indices; default 62).",
)
@weather_skill.argument(
    "--detrend", action="store_true", help="Remove a linear trend in year from every index."
)
@weather_skill.argument(
    "--strong",
    type=float,
    default=1.0,
    help="An index screens only when the target's |z| reaches this (default 1.0).",
)
@weather_skill.argument(
    "--keep-years",
    type=int,
    default=10,
    help="Years kept by the index screen (default 10).",
)
@weather_skill.argument(
    "--rain-days", type=int, default=14, help="Rainfall look-back in days (default 14)."
)
@weather_skill.argument("--keep", type=int, default=30, help="Dates kept (default 30).")
@weather_skill.argument(
    "--max-per-year", type=int, default=3, help="Most dates kept per year (default 3)."
)
@weather_skill.argument(
    "--min-sep-days",
    type=int,
    default=7,
    help="Kept dates are at least this many days apart (default 7).",
)
@weather_skill.argument(
    "--holdout-days",
    type=int,
    default=183,
    help="Dates this close to the init are never candidates (default 183).",
)
@weather_skill.argument(
    "--emit",
    choices=["years", "dates", "json"],
    default="years",
    help="stdout: kept years comma-separated (default, for --years), kept dates, or JSON.",
)
def analog_screen(
    date,
    index,
    index_variable,
    rain,
    rain_variable,
    years,
    window_days,
    index_days,
    index_max_age,
    detrend,
    strong,
    keep_years,
    rain_days,
    keep,
    max_per_year,
    min_sep_days,
    holdout_days,
    emit,
    output,
    **kwargs,
):
    """Screen past dates for analogs of an init date: climate indices first, then recent rainfall.

    The candidates are the dates within --window-days of the init's calendar day in every
    history year. Indices that are strong for the target (|z| >= --strong) keep the
    --keep-years closest years; the rainfall of the --rain-days before each date then ranks
    the dates of those years. Writes the scores to -o and prints the kept years.
    """
    import pandas as pd

    for flag, value, low in (
        ("--window-days", window_days, 0),
        ("--index-days", index_days, 1),
        ("--index-max-age", index_max_age, 0),
        ("--keep-years", keep_years, 1),
        ("--rain-days", rain_days, 1),
        ("--keep", keep, 1),
        ("--max-per-year", max_per_year, 1),
        ("--min-sep-days", min_sep_days, 1),
        ("--holdout-days", holdout_days, 0),
    ):
        if value < low:
            raise UsageError(f"{flag} must be at least {low}; got {value}")
    if not index and not rain:
        raise UsageError("pass --index, --rain, or both")
    if index_variable and not index:
        raise UsageError("--index-variable needs --index")
    if rain_variable and not rain:
        raise UsageError("--rain-variable needs --rain")

    init = pd.Timestamp(date).normalize()
    series, index_units = _index_series(index, index_variable) if index else ({}, {})
    sources, rain_units = [], ""
    for ds in rain or ():
        da, rain_units = _rain_source(ds, rain_variable)
        sources.append(da)

    # history years and their candidate dates
    if years:
        year_list = _parse_years(years)
    else:
        stamps = [s.index for s in series.values()] + [da["time"].to_index() for da in sources]
        first = min(t.min() for t in stamps if len(t))
        last = max(t.max() for t in stamps if len(t))
        year_list = list(range(first.year, last.year + 1))
    year_list = [y for y in year_list if abs((_in_year(init, y) - init).days) >= holdout_days]
    if not year_list:
        raise UsageError(
            f"no history year is at least --holdout-days ({holdout_days}) from the init"
        )
    offsets = range(-window_days, window_days + 1)
    dates_by_year = {}
    for y in year_list:
        centre = _in_year(init, y)
        days = [centre + pd.Timedelta(days=o) for o in offsets]
        days = [d for d in days if abs((d - init).days) >= holdout_days]
        if days:
            dates_by_year[y] = days

    # stage 1: indices
    if series:
        idx = _index_screen(
            series, init, year_list, index_days, index_max_age, detrend, strong, keep_years
        )
        kept_years = [y for y, k in zip(year_list, idx["kept"], strict=True) if k]
        used = ", ".join(
            f"{n} z={idx['z_target'][idx['names'].index(n)]:+.2f}" for n in idx["used"]
        )
        print(
            f"Index screen: {used or 'no strong index'}; "
            f"{len(kept_years)} of {len(year_list)} years kept.",
            file=sys.stderr,
        )
    else:
        idx = None
        kept_years = list(year_list)
    if not kept_years:
        raise DataError("no history year has every strong index")

    # stage 2: rainfall
    year_of = {d: y for y, ds in dates_by_year.items() for d in ds}
    if sources:
        dist, source_of, target_source = _rain_screen(
            sources, init, {y: dates_by_year.get(y, []) for y in kept_years}, rain_days,
            holdout_days,
        )  # fmt: skip
        chosen = _select(dist, year_of, keep, max_per_year, min_sep_days)
        print(
            f"Rain screen: {len(dist)} dates scored (target from --rain input "
            f"{target_source}); {len(chosen)} kept.",
            file=sys.stderr,
        )
    else:
        dist, source_of = {}, {}
        chosen = [_in_year(init, y) for y in kept_years]
    if not chosen:
        raise DataError("no candidate date has rainfall for its whole look-back")

    rank = {d: i + 1 for i, d in enumerate(chosen)}
    kept_list = sorted({year_of.get(d, d.year) for d in chosen})
    if emit == "json":
        print(
            json.dumps(
                {
                    "date": f"{init:%Y-%m-%d}",
                    "years": kept_list,
                    "dates": [f"{d:%Y-%m-%d}" for d in chosen],
                    "strong_indices": idx["used"] if idx else [],
                }
            )
        )
    elif emit == "dates":
        print(",".join(f"{d:%Y-%m-%d}" for d in sorted(chosen)))
    else:
        print(",".join(str(y) for y in kept_list))

    if output is None:
        return None
    return _scores(
        init, year_list, idx, index_units, dates_by_year, kept_years, dist, source_of, rank,
        rain_units, detrend, strong, window_days, index_days, rain_days,
    )  # fmt: skip


def _scores(
    init, year_list, idx, index_units, dates_by_year, kept_years, dist, source_of, rank,
    rain_units, detrend, strong, window_days, index_days, rain_days,
):  # fmt: skip
    """The per-year and per-date scores as a Dataset."""
    import numpy as np
    import pandas as pd
    import xarray as xr

    out = xr.Dataset(coords={"year": np.asarray(year_list, dtype=np.int32)})
    out["year"].attrs = {"long_name": "history year (the init's calendar day falls in it)"}
    if idx is not None:
        for j, name in enumerate(idx["names"]):
            units = index_units.get(name, "")
            out[f"{name}_value"] = (
                "year",
                idx["hist"][:, j].astype(np.float32),
                {"long_name": f"{name}, {index_days}-day look-back mean", "units": units},
            )
            out[f"{name}_z"] = (
                "year",
                idx["z_hist"][:, j].astype(np.float32),
                {
                    "long_name": f"{name} standardized over the history years",
                    "units": "1",
                    "target_value": float(idx["target"][j]),
                    "target_z": float(idx["z_target"][j]),
                    "screens": int(name in idx["used"]),
                },
            )
        out["index_distance"] = (
            "year",
            idx["distance"].astype(np.float32),
            {"long_name": "RMS z distance to the target over the strong indices", "units": "1"},
        )
    out["kept_by_index"] = (
        "year",
        np.isin(year_list, kept_years).astype(np.int8),
        {"long_name": "year kept by the index screen", "flag_values": "0 1"},
    )
    dates = sorted(d for y in kept_years for d in dates_by_year.get(y, []))
    if dist:
        dates = [d for d in dates if d in dist]
        out = out.assign_coords(
            candidate_date=("candidate", pd.DatetimeIndex(dates).values),
            candidate_year=(
                "candidate",
                np.array([y for d in dates for y, ds in dates_by_year.items() if d in ds],
                         dtype=np.int32),
            ),
        )  # fmt: skip
        out["rain_distance"] = (
            "candidate",
            np.array([dist[d] for d in dates], dtype=np.float32),
            {
                "long_name": f"latitude-weighted RMS distance of {rain_days}-day sqrt-rain z",
                "units": "1",
            },
        )
        out["rain_source"] = (
            "candidate",
            np.array([source_of[d] for d in dates], dtype=np.int8),
            {"long_name": "1-based --rain input the date's rainfall came from"},
        )
        out["rank"] = (
            "candidate",
            np.array([rank.get(d, 0) for d in dates], dtype=np.int16),
            {"long_name": "rank among the kept dates (0 = not kept)"},
        )
    else:
        chosen = sorted(rank)
        out = out.assign_coords(
            candidate_date=("candidate", pd.DatetimeIndex(chosen).values),
            candidate_year=("candidate", np.array([d.year for d in chosen], dtype=np.int32)),
        )
        out["rank"] = (
            "candidate",
            np.array([rank[d] for d in chosen], dtype=np.int16),
            {"long_name": "rank among the kept dates"},
        )
    out.attrs = {
        "title": "Analog screen scores",
        "analog_target_date": f"{init:%Y-%m-%d}",
        "analog_kept_dates": ",".join(f"{d:%Y-%m-%d}" for d in sorted(rank)),
        "analog_strong_indices": ",".join(idx["used"]) if idx else "",
        "analog_window_days": window_days,
        "analog_index_days": index_days,
        "analog_rain_days": rain_days,
        "analog_detrend": int(detrend),
        "analog_strong": strong,
        "analog_rain_units": rain_units,
    }
    return out


if __name__ == "__main__":
    analog_screen()
