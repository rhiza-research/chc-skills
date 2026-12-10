# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "cftime",
#   "dask",
#   "numpy",
#   "pandas",
#   "scipy",
#   "xarray",
#   "zarr",
# ]
# ///
"""Compute a CHC-style rainfall early estimate for a window: total, anomaly, percent of average, SPI and rank, from observations continued by forecasts and historical years."""

from __future__ import annotations

import re
import sys
import warnings

from weather_skills_core import Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

# Method (CHC Early Estimates, https://chc.ucsb.edu/monitoring/early-estimates/info):
#   * The window total is built day by day from sources in priority order: observations,
#     then each --forecast in turn for the days after the previous source ends, then an
#     optional continuation (the climatological mean, or each historical / analog year's
#     observed rain for the remaining days, one scenario per year).
#   * Every year in the observations gives the same calendar window's total. The average
#     is the mean over the reference years (CHC: 1996-2025). Anomaly = total - average.
#   * Percent of average adds 1 mm per pentad (at most 10 mm) to both totals, as CHC does,
#     so dry areas do not swing to extreme percentages.
#   * SPI: a gamma distribution fitted by maximum likelihood to the reference totals
#     (zeros mixed in by their share), H(x) = q + (1 - q) G(x), index = Phi^-1(H).
#   * Rank: among every historical year plus the target, 1 = driest (CHC: 1981-present).
#   * With scenarios or ensemble members, the share of outcomes below the reference
#     years' lower tercile, between, and above the upper tercile (CHC's SPPP).
# Checked against CHC's Kenya GeoTIFFs for 6 Nov - 5 Dec 2026: total, anomaly and
# percent of average within 0.03 (mm or %) on average, SPI within 0.002, rank 98.6% exact.

UNITS = ("day", "pentad", "dekad", "month")
P_CLIP = 1e-6
GRINGORTEN_A = 0.44
OUTCOME_DIMS = ("scenario", "number")


# --------------------------------------------------------------------------- calendar


def parse_length(spec):
    """'6 pentad' -> (6, 'pentad'). Plural units are accepted."""
    m = re.fullmatch(r"\s*(\d+)\s*([a-z]+?)s?\s*", spec or "")
    if not m or m.group(2) not in UNITS:
        raise UsageError(
            f"--length takes a count and a unit ({', '.join(UNITS)}), e.g. '6 pentad'; got {spec!r}."
        )
    n = int(m.group(1))
    if n < 1:
        raise UsageError("--length must be at least 1.")
    return n, m.group(2)


def period_start(day, unit):
    """Start of the CHC calendar period holding ``day``.

    Pentads start on days 1, 6, 11, 16, 21, 26 and dekads on 1, 11, 21; the last one runs to
    the end of the month.
    """
    import pandas as pd

    day = pd.Timestamp(day).normalize()
    if unit == "pentad":
        return day.replace(day=1 + 5 * min((day.day - 1) // 5, 5))
    if unit == "dekad":
        return day.replace(day=1 + 10 * min((day.day - 1) // 10, 2))
    if unit == "month":
        return day.replace(day=1)
    return day


def period_end(day, unit):
    """Last day of the CHC calendar period holding ``day``."""
    import pandas as pd

    day = pd.Timestamp(day).normalize()
    if unit == "day":
        return day
    if unit == "month" or (unit == "pentad" and day.day > 25) or (unit == "dekad" and day.day > 20):
        return day + pd.offsets.MonthEnd(0)
    step = 5 if unit == "pentad" else 10
    return period_start(day, unit) + pd.Timedelta(days=step - 1)


def window_from_length(end, n, unit):
    """First day of the ``n`` calendar periods ending with the period that ends on ``end``."""
    import pandas as pd

    start = period_start(end, unit)
    for _ in range(n - 1):
        start = period_start(start - pd.Timedelta(days=1), unit)
    return start


def last_complete_end(day, unit):
    """The last period end on or before ``day``."""
    import pandas as pd

    day = pd.Timestamp(day).normalize()
    if period_end(day, unit) == day:
        return day
    return period_start(day, unit) - pd.Timedelta(days=1)


def parse_years(specs):
    """'1997,2015 2023' (repeatable) -> sorted unique ints."""
    if not specs:
        return None
    if isinstance(specs, str):
        specs = [specs]
    years = []
    for spec in specs:
        for tok in re.split(r"[,\s]+", spec.strip()):
            if not tok:
                continue
            if not re.fullmatch(r"\d{4}", tok):
                raise UsageError(f"--continuation-years takes four-digit years; got {tok!r}.")
            years.append(int(tok))
    return sorted(set(years))


def parse_reference(spec):
    m = re.fullmatch(r"\s*(\d{4})\s*-\s*(\d{4})\s*", spec or "")
    if not m or int(m.group(1)) > int(m.group(2)):
        raise UsageError(f"--reference takes YYYY-YYYY, e.g. 1996-2025; got {spec!r}.")
    return int(m.group(1)), int(m.group(2))


# --------------------------------------------------------------------------- daily series


def _interval(ds, da, dim):
    """Per-sample [start, end) of ``da`` along ``dim`` as two DatetimeIndex."""
    import numpy as np
    import pandas as pd

    starts = pd.DatetimeIndex(np.asarray(da[dim].values))
    for name in (f"{dim}_bounds", "time_bounds", "step_bounds"):
        if name in ds.coords or name in ds.data_vars:
            b = ds[name]
            if dim in b.dims and b.sizes[dim] == len(starts):
                v = np.asarray(b.values)
                if np.issubdtype(v.dtype, np.datetime64):
                    return pd.DatetimeIndex(v[:, 0]), pd.DatetimeIndex(v[:, 1])
    spec = da.attrs.get("data_interval") or ds.attrs.get("data_interval")
    spec = spec or da.attrs.get("aggregation_period") or ds.attrs.get("aggregation_period")
    if spec:
        s = str(spec).strip().lower()
        if re.fullmatch(r"1\s*months?", s):
            return starts, starts + pd.offsets.MonthBegin(1)
        if re.fullmatch(r"1\s*dekads?", s):
            return starts, starts + pd.Timedelta(days=10)
        try:
            return starts, starts + pd.Timedelta(s.replace("days", "day"))
        except ValueError:
            pass
    if len(starts) < 2:
        raise UsageError(
            f"cannot tell how long each {dim} sample lasts: no {dim}_bounds and no data_interval attr."
        )
    step = pd.Series(starts).diff().median()
    return starts, starts + step


def _to_mm_per_day(da, name, lengths_days):
    """Convert a (pint-quantified or plain) rate or per-sample amount to mm/day."""
    units = getattr(getattr(da, "pint", None), "units", None)
    if units is None:
        u = str(da.attrs.get("units", "")).replace(" ", "")
        if u in ("mmday-1", "mm/day", "mmd-1", "mm/d"):
            return da.astype("float32")
        if u == "mm":
            return (da / lengths_days).astype("float32")
        raise UsageError(f"{name!r} has units {da.attrs.get('units')!r}; need mm day-1 or mm.")
    try:
        return da.pint.to("mm / day").pint.dequantify().astype("float32")
    except Exception:  # noqa: BLE001 - pint raises DimensionalityError
        try:
            return (da.pint.to("mm").pint.dequantify() / lengths_days).astype("float32")
        except Exception:  # noqa: BLE001
            raise UsageError(
                f"{name!r} is in {units}; need a rainfall rate (mm day-1) or amount (mm). "
                "Convert it first with unit-convert."
            ) from None


def daily_series(ds, var, label):
    """A source as daily mm/day on ``time``, plus the covered days.

    Observations carry ``time``; forecasts carry ``step`` with a single init ``time``. Each
    sample's rate is spread over the days it covers; sub-daily samples are averaged per
    complete day.
    """
    import numpy as np
    import pandas as pd
    import xarray as xr

    if var not in ds.data_vars:
        raise UsageError(f"{label}: no variable {var!r}; variables: {list(ds.data_vars)}.")
    da = ds[var]
    if "step" in da.dims:
        if "time" in da.dims:
            if da.sizes["time"] != 1:
                raise UsageError(
                    f"{label}: {da.sizes['time']} inits; pass one forecast init per --forecast "
                    "(select --dim time first)."
                )
            da = da.isel(time=0)
        if "valid_time" in da.coords and "step" in da["valid_time"].dims:
            valid = pd.DatetimeIndex(np.asarray(da["valid_time"].values))
        else:
            valid = pd.DatetimeIndex(np.asarray(ds["time"].values).ravel()[0] + da["step"].values)
        da = da.drop_vars(
            [c for c in da.coords if c not in da.dims and c != "number"], errors="ignore"
        )
        da = da.rename(step="time").assign_coords(time=valid.values)
        if "step_bounds" in ds:
            init = np.asarray(ds["time"].values).ravel()[0]
            sb = np.asarray(ds["step_bounds"].values) + init
            starts, ends = pd.DatetimeIndex(sb[:, 0]), pd.DatetimeIndex(sb[:, 1])
        else:
            starts, ends = _interval(ds, da, "time")
    elif "time" in da.dims:
        da = da.drop_vars(
            [c for c in da.coords if c not in da.dims and c != "number"], errors="ignore"
        )
        starts, ends = _interval(ds, da, "time")
    else:
        raise UsageError(f"{label}: {var!r} has neither a time nor a step dim.")

    order = np.argsort(starts.values)
    da = da.isel(time=order)
    starts, ends = starts[order], ends[order]
    lengths = (ends - starts) / pd.Timedelta(days=1)
    if (lengths <= 0).any():
        raise UsageError(f"{label}: samples with zero or negative length.")
    lengths_da = xr.DataArray(np.asarray(lengths, "float64"), dims="time")
    da = _to_mm_per_day(da, var, lengths_da)

    if (lengths < 1).all():
        # Sub-daily: average complete days only.
        per_day = round(1 / float(np.median(lengths)))
        da = da.assign_coords(time=starts.values)
        counts = da.notnull().any([d for d in da.dims if d != "time"]).resample(time="1D").sum()
        daily = da.resample(time="1D").mean()
        full = np.asarray(counts.values) >= per_day
        daily = daily.isel(time=np.nonzero(full)[0])
        return daily, pd.DatetimeIndex(daily["time"].values)
    if not np.allclose(lengths, np.round(lengths)) or (lengths < 1).any():
        raise UsageError(
            f"{label}: samples mix sub-daily and daily lengths; aggregate to daily first."
        )
    first = starts.normalize().min()
    last = (ends - pd.Timedelta(days=1)).normalize().max()
    days = pd.date_range(first, last, freq="D")
    idx = np.searchsorted(starts.normalize().values, days.values, side="right") - 1
    ok = (idx >= 0) & (days.values < ends.normalize().values[np.clip(idx, 0, None)])
    picked = da.isel(time=np.clip(idx, 0, None)).assign_coords(time=days.values)
    picked = picked.isel(time=np.nonzero(ok)[0])
    return picked, pd.DatetimeIndex(picked["time"].values)


def _match_grid(da, ref, label):
    """Give ``da`` the spatial coords of ``ref`` when they agree to 1e-6."""
    import numpy as np

    for dim in ref.dims:
        if dim in ("time", "number"):
            continue
        if dim not in da.dims:
            raise UsageError(f"{label}: no {dim!r} dim; the observations have it.")
        a, b = np.asarray(da[dim].values), np.asarray(ref[dim].values)
        same = a.shape == b.shape and (
            np.array_equal(a, b) if a.dtype.kind in "OUS" else np.allclose(a, b, atol=1e-6)
        )
        if not same:
            raise UsageError(
                f"{label}: its {dim} differs from the observations'. Put it on the observation "
                "grid first: coarsen or downscale with --reference-grid OBS.zarr."
            )
        da = da.assign_coords({dim: ref[dim].values})
    extra = [d for d in da.dims if d not in ref.dims and d not in ("time", "number")]
    if extra:
        raise UsageError(f"{label}: extra dims {extra}; select or average them first.")
    return da


# --------------------------------------------------------------------------- statistics


def gamma_fit(ref):
    """Maximum-likelihood gamma shape and scale along axis 0, plus the share of zeros."""
    import numpy as np
    from scipy.special import digamma, polygamma

    finite = np.isfinite(ref)
    n = finite.sum(axis=0)
    pos = finite & (ref > 0)
    n_pos = pos.sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        q = np.where(n > 0, (finite & (ref == 0)).sum(axis=0) / n, np.nan)
        mean = np.where(pos, ref, 0.0).sum(axis=0) / n_pos
        a_stat = (
            np.log(mean) - np.where(pos, np.log(np.where(pos, ref, 1.0)), 0.0).sum(axis=0) / n_pos
        )
        ok = (n_pos >= 3) & (a_stat > 1e-12)
        a_stat = np.where(ok, a_stat, 1.0)
        alpha = (1 + np.sqrt(1 + 4 * a_stat / 3)) / (4 * a_stat)
        for _ in range(8):
            f = np.log(alpha) - digamma(alpha) - a_stat
            alpha = np.maximum(alpha - f / (1 / alpha - polygamma(1, alpha)), 1e-6)
        alpha = np.where(ok, alpha, np.nan)
        beta = mean / alpha
    return alpha, beta, q


def spi_gamma(cur, ref):
    """Gamma SPI of ``cur`` (any leading dims, then cells) against ``ref`` (years, cells)."""
    import numpy as np
    from scipy.special import gammainc, ndtri

    alpha, beta, q = gamma_fit(ref)
    with np.errstate(invalid="ignore", divide="ignore"):
        p = q + (1 - q) * gammainc(alpha, np.maximum(cur, 0) / beta)
        z = ndtri(np.clip(p, P_CLIP, 1 - P_CLIP))
    return np.where(np.isfinite(cur) & np.isfinite(alpha), z, np.nan)


def spi_empirical(cur, ref):
    """Gringorten SPI of ``cur`` ranked as if added to the reference values (years first)."""
    import numpy as np
    from scipy.special import ndtri

    rank, n = rank_among(cur, ref)
    with np.errstate(invalid="ignore", divide="ignore"):
        z = ndtri((rank - GRINGORTEN_A) / (n + 1 - 2 * GRINGORTEN_A))
    return np.where(np.isfinite(cur), z, np.nan)


def rank_among(cur, hist):
    """Rank of ``cur`` among ``hist`` (years first) plus itself; 1 = smallest, ties averaged."""
    import numpy as np

    extra = cur.ndim - (hist.ndim - 1)
    h = hist.reshape(hist.shape[:1] + (1,) * extra + hist.shape[1:])
    less = (h < cur[None]).sum(axis=0)
    equal = (h == cur[None]).sum(axis=0)
    n = np.isfinite(hist).sum(axis=0) + 1
    rank = less + (equal + 2) / 2.0
    return np.where(np.isfinite(cur), rank, np.nan), np.broadcast_to(n, cur.shape)


# --------------------------------------------------------------------------- the skill


@weather_skill(name="early-estimate", version=_SKILL_VERSION)
@weather_skill.argument(
    "--obs",
    type=Dataset("any"),
    action="append",
    required=True,
    help="Observed rainfall Zarr(s) on time, e.g. chirps-fetch; repeat to join several. Must "
    "hold the same window in past years for the climatology.",
)
@weather_skill.argument(
    "--forecast",
    type=Dataset("any"),
    action="append",
    help="Forecast Zarr (one init, step dim) on the observation grid; repeat in priority "
    "order, e.g. CHIRPS-GEFS then a subseasonal forecast.",
)
@weather_skill.argument("--variable", "-v", help="Rainfall variable. Default: precip.")
@weather_skill.argument("--start-time", help="First day of the window.")
@weather_skill.argument(
    "--end-time", help="Last day of the window. Default: the last day the sources cover."
)
@weather_skill.argument(
    "--length",
    help="Window as CHC calendar periods ending on the end day: '6 pentad', '3 dekad', "
    "'3 month', '30 day'. Instead of --start-time.",
)
@weather_skill.argument(
    "--continuation",
    choices=["none", "climatology", "years"],
    default="none",
    help="Fill days after the last source up to --end-time: none, the climatological mean, "
    "or each historical year's rain (one scenario per year). Default: none.",
)
@weather_skill.argument(
    "--continuation-years",
    action="append",
    help="With --continuation years: these years only (analogs), e.g. '1997 2015 2023'. "
    "Default: every year in the observations.",
)
@weather_skill.argument(
    "--reference", default="1996-2025", help="Climatology years. Default: 1996-2025 (CHC)."
)
@weather_skill.argument(
    "--spi",
    choices=["gamma", "empirical"],
    default="gamma",
    help="SPI method: gamma fit (CHC) or Gringorten ranks. Default: gamma.",
)
@weather_skill.argument(
    "--poa-offset",
    default="chc",
    help="mm added to both totals in percent of average: 'chc' (1 mm per pentad, at most 10) "
    "or a number. Default: chc.",
)
@weather_skill.argument(
    "--min-years",
    type=int,
    default=20,
    help="Fewest reference years per cell; fewer gives NaN. Default: 20.",
)
def early_estimate(
    obs,
    forecast,
    variable,
    start_time,
    end_time,
    length,
    continuation,
    continuation_years,
    reference,
    spi,
    poa_offset,
    min_years,
    output,
    **kwargs,
):
    """Compute a CHC-style rainfall early estimate for a window: total, anomaly, percent of average, SPI and rank, from observations continued by forecasts and historical years."""
    import numpy as np
    import pandas as pd
    import xarray as xr

    var = variable or "precip"
    obs_list = obs if isinstance(obs, list) else [obs]
    fc_list = forecast if isinstance(forecast, list) else ([forecast] if forecast else [])
    if start_time and length:
        raise UsageError("pass --start-time or --length, not both.")
    if not start_time and not length:
        raise UsageError("pass --length (e.g. '6 pentad') or --start-time.")
    if min_years < 3:
        raise UsageError("--min-years must be >= 3.")
    ref_years = parse_reference(reference)
    cont_years = parse_years(continuation_years)
    if cont_years and continuation != "years":
        raise UsageError("--continuation-years needs --continuation years.")
    n_len, unit = parse_length(length) if length else (None, None)

    # ---- observations: one daily series
    parts = []
    for k, ds in enumerate(obs_list, 1):
        da, _days = daily_series(ds, var, f"--obs #{k}")
        if "number" in da.dims:
            raise UsageError(f"--obs #{k} has members (number); observations must be single.")
        parts.append(da)
    obs_da = xr.concat(parts, dim="time", join="exact") if len(parts) > 1 else parts[0]
    obs_da = obs_da.sortby("time")
    t = pd.DatetimeIndex(obs_da["time"].values)
    if t.has_duplicates:
        keep = ~t.duplicated(keep="last")
        obs_da = obs_da.isel(time=np.nonzero(keep)[0])
        t = t[keep]
    space_ref = obs_da.isel(time=0, drop=True)
    obs_days = set(t)

    fcs = []
    for k, ds in enumerate(fc_list, 1):
        da, days = daily_series(ds, var, f"--forecast #{k}")
        da = _match_grid(da, space_ref, f"--forecast #{k}")
        init = pd.Timestamp(np.asarray(ds["time"].values).ravel()[0]) if "time" in ds else None
        src = ds.attrs.get("weather_skills_source") or ds[var].attrs.get(
            "weather_skills_source", ""
        )
        fcs.append((da, days, init, src))
    members = {da.sizes["number"] for da, *_ in fcs if "number" in da.dims}
    if len(members) > 1:
        raise UsageError(
            f"forecasts have different member counts {sorted(members)}; average the members "
            "of one first (summarize-dim --dim number --method mean)."
        )

    # ---- the window
    def sources_end(start):
        """Last day covered without a gap from ``start`` by obs, then the forecasts."""
        cur = start
        while cur in obs_days:
            cur += pd.Timedelta(days=1)
        for k, (_da, days, *_) in enumerate(fcs, 1):
            if days.min() > cur:
                raise UsageError(
                    f"--forecast #{k} starts {days.min().date()} but the window needs "
                    f"{cur.date()} next: no source covers the days between."
                )
            dset = set(days)
            while cur in dset:
                cur += pd.Timedelta(days=1)
        return cur - pd.Timedelta(days=1)

    obs_end = t.max()
    if end_time is not None:
        end = pd.Timestamp(end_time)
    else:
        if continuation != "none":
            raise UsageError("--continuation fills up to --end-time; pass --end-time.")
        first = pd.Timestamp(start_time) if start_time else obs_end
        end = sources_end(first)
        if end < first:
            raise UsageError(f"no source covers {first.date()}, the first day of the window.")
        if unit:
            end = last_complete_end(end, unit)
    if unit:
        if period_end(end, unit) != end:
            raise UsageError(
                f"--end-time {end.date()} is not the last day of a {unit}; with --length it "
                f"must be (e.g. {period_end(end, unit).date()})."
            )
        start = window_from_length(end, n_len, unit)
    else:
        start = pd.Timestamp(start_time)
    if start > end:
        raise UsageError(f"the window is empty: {start.date()} to {end.date()}.")
    n_days = (end - start).days + 1
    if n_days > 366:
        raise UsageError("the window is longer than a year.")
    pentads = n_len if unit == "pentad" else max(1, round(n_days / 5))

    # ---- assemble the target window
    sources = []
    cursor = start
    obs_take_end = min(end, obs_end)
    obs_total = None
    if cursor <= obs_take_end and cursor in obs_days:
        want = pd.date_range(cursor, obs_take_end, freq="D")
        missing = [d for d in want if d not in obs_days]
        if missing:
            raise UsageError(
                f"--obs misses {len(missing)} day(s) in the window, first {missing[0].date()}."
            )
        obs_total = obs_da.sel(time=want.values).sum("time", skipna=False)
        sources.append(f"observed {cursor.date()}..{obs_take_end.date()} ({len(want)} days)")
        cursor = obs_take_end + pd.Timedelta(days=1)
    fc_totals = []
    for k, (da, days, init, src) in enumerate(fcs, 1):
        if cursor > end:
            break
        dset = set(days)
        if days.max() < cursor:
            print(
                f"  --forecast #{k} ends {days.max().date()}, before the days still needed",
                file=sys.stderr,
            )
            continue
        if cursor not in dset:
            raise UsageError(
                f"--forecast #{k} starts {days.min().date()} but the window needs {cursor.date()} "
                "next: no source covers the days between."
            )
        last = min(end, days.max())
        want = pd.date_range(cursor, last, freq="D")
        if any(d not in dset for d in want):
            raise UsageError(f"--forecast #{k} has gaps between {cursor.date()} and {last.date()}.")
        fc_totals.append(da.sel(time=want.values).sum("time", skipna=False))
        label = f"forecast #{k}" + (
            f" ({src}, init {init.date()})" if src and init is not None else ""
        )
        sources.append(f"{label} {cursor.date()}..{last.date()} ({len(want)} days)")
        cursor = last + pd.Timedelta(days=1)
    remaining = (end - cursor).days + 1 if cursor <= end else 0
    if remaining and continuation == "none":
        raise UsageError(
            f"the sources end {(cursor - pd.Timedelta(days=1)).date()}, {remaining} day(s) short of "
            f"{end.date()}: add a --forecast, pass --continuation, or end the window earlier."
        )
    if not remaining and continuation != "none":
        print(
            f"  --continuation {continuation} not used: the sources cover the window",
            file=sys.stderr,
        )

    # ---- historical windows
    y0 = start.year
    years_avail = sorted({d.year for d in obs_days})

    def window_sum(a, b):
        want = pd.date_range(a, b, freq="D")
        if any(d not in obs_days for d in want):
            return None
        return obs_da.sel(time=want.values).sum("time", skipna=False).values.astype("float64")

    hist_years, hist = [], []
    for y in range(years_avail[0] - 1, years_avail[-1] + 1):
        if y == y0:
            continue
        off = pd.DateOffset(years=y - y0)
        s = window_sum(start + off, end + off)
        if s is not None:
            hist_years.append(y)
            hist.append(s)
    if not hist:
        raise UsageError(
            f"--obs holds no earlier year with the full window {start:%m-%d}..{end:%m-%d}; "
            "fetch the same window for past years (e.g. 1981 onwards)."
        )
    hist = np.stack(hist)
    hist_years = np.array(hist_years)
    in_ref = (hist_years >= ref_years[0]) & (hist_years <= ref_years[1])
    if in_ref.sum() < min_years:
        raise UsageError(
            f"only {int(in_ref.sum())} year(s) of {ref_years[0]}-{ref_years[1]} have the full window "
            f"in --obs (years with it: {hist_years.min()}-{hist_years.max()}); need --min-years "
            f"{min_years}. Fetch the missing years or change --reference."
        )
    ref = hist[in_ref]

    # ---- continuation
    dims = list(space_ref.dims)
    known = None
    for part in [obs_total, *fc_totals]:
        if part is not None:
            known = part if known is None else known + part
    if known is None:
        known = xr.zeros_like(space_ref, dtype="float32")
    cont_total = None
    if remaining:
        c0 = cursor
        rem_years, rem = [], []
        for y in range(years_avail[0] - 1, years_avail[-1] + 1):
            if y == y0:
                continue
            off = pd.DateOffset(years=y - y0)
            s = window_sum(c0 + off, end + off)
            if s is not None:
                rem_years.append(y)
                rem.append(s)
        rem_years = np.array(rem_years)
        if continuation == "climatology":
            sel = (rem_years >= ref_years[0]) & (rem_years <= ref_years[1])
            if sel.sum() < min_years:
                raise UsageError(
                    f"only {int(sel.sum())} reference year(s) cover {c0:%m-%d}..{end:%m-%d} in --obs."
                )
            clim = np.nanmean(np.stack(rem)[sel], axis=0)
            cont_total = xr.DataArray(clim.astype("float32"), dims=dims, coords=space_ref.coords)
            sources.append(
                f"climatological mean {ref_years[0]}-{ref_years[1]} {c0.date()}..{end.date()} ({remaining} days)"
            )
        else:
            wanted = cont_years or [int(y) for y in rem_years]
            lacking = [y for y in wanted if y not in set(rem_years.tolist())]
            if lacking:
                raise UsageError(
                    f"--continuation-years {lacking}: --obs does not cover {c0:%m-%d}..{end:%m-%d} "
                    "in those years."
                )
            pick = [list(rem_years).index(y) for y in wanted]
            cont_total = xr.DataArray(
                np.stack(rem)[pick].astype("float32"),
                dims=["scenario", *dims],
                coords={"scenario": np.array(wanted, "int32"), **space_ref.coords},
            )
            cont_total["scenario"].attrs.update(long_name="year whose rain continues the window")
            sources.append(
                f"{'analog' if cont_years else 'historical'} years {' '.join(map(str, wanted))} "
                f"{c0.date()}..{end.date()} ({remaining} days)"
            )
    total = known if cont_total is None else known + cont_total
    lead = [d for d in OUTCOME_DIMS if d in total.dims]
    total = total.transpose(*lead, *dims)
    cur = np.asarray(total.values, "float64")

    # ---- products
    with np.errstate(invalid="ignore", divide="ignore"):
        n_ref = np.isfinite(ref).sum(axis=0)
        thin = n_ref < min_years
        average = np.where(thin, np.nan, np.nansum(ref, axis=0) / np.maximum(n_ref, 1))
        anomaly = cur - average
        if str(poa_offset).strip().lower() == "chc":
            offset = float(min(pentads, 10))
        else:
            try:
                offset = float(poa_offset)
            except ValueError:
                raise UsageError(
                    f"--poa-offset takes 'chc' or a number of mm; got {poa_offset!r}."
                ) from None
            if offset < 0:
                raise UsageError("--poa-offset must be >= 0.")
        poa = 100.0 * (cur + offset) / (average + offset)
        if spi == "gamma":
            if np.nanmin(np.where(np.isfinite(ref), ref, np.inf), initial=np.inf) < 0:
                raise UsageError("the observations have negative totals; use --spi empirical.")
            index = spi_gamma(cur, ref)
        else:
            index = spi_empirical(cur, ref)
        index = np.where(thin, np.nan, index)
        rank, count = rank_among(cur, hist)
        dry = np.where(np.isfinite(average), (average < pentads * 1.0).astype("float32"), np.nan)

    out_dims = [*lead, *dims]
    coords = {k: v for k, v in total.coords.items() if set(v.dims) <= set(out_dims)}

    def field(values, units, long_name, **attrs):
        values = np.asarray(values, "float32")
        d = out_dims if values.ndim == len(out_dims) else dims
        return xr.DataArray(
            values,
            dims=d,
            coords={k: c for k, c in coords.items() if set(c.dims) <= set(d)},
            attrs={"units": units, "long_name": long_name, **attrs},
        )

    period = f"{start:%Y-%m-%d} to {end:%Y-%m-%d}"
    out = xr.Dataset()
    out[f"{var}_total"] = field(cur, "mm", f"total {var}, {period}")
    if obs_total is not None:
        out[f"{var}_observed_total"] = field(
            obs_total.transpose(*dims).values, "mm", "observed part of the total"
        )
    if fc_totals:
        fsum = fc_totals[0]
        for f in fc_totals[1:]:
            fsum = fsum + f
        fl = [d for d in OUTCOME_DIMS if d in fsum.dims]
        fvals = fsum.transpose(*fl, *dims).values
        out[f"{var}_forecast_total"] = xr.DataArray(
            np.asarray(fvals, "float32"),
            dims=[*fl, *dims],
            coords={k: c for k, c in coords.items() if set(c.dims) <= {*fl, *dims}},
            attrs={"units": "mm", "long_name": "forecast part of the total"},
        )
    out[f"{var}_average"] = field(average, "mm", f"mean total {ref_years[0]}-{ref_years[1]}")
    out[f"{var}_anomaly"] = field(
        anomaly, "mm", f"total minus the {ref_years[0]}-{ref_years[1]} mean"
    )
    out[f"{var}_percent_of_average"] = field(poa, "%", "percent of average", poa_offset_mm=offset)
    out[f"{var}_spi"] = field(
        index, "1", f"standardized precipitation index ({spi})", distribution=spi
    )
    out[f"{var}_rank"] = field(
        rank, "1", f"rank among {hist_years.min()}-{hist_years.max()} and {y0} (1 = driest)"
    )
    out[f"{var}_rank_count"] = field(count, "1", "number of years ranked among")
    out[f"{var}_dry_mask"] = field(
        dry, "1", f"1 where the {ref_years[0]}-{ref_years[1]} mean is below 1 mm per pentad"
    )
    if lead:
        with np.errstate(invalid="ignore"):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN cells (sea)
                lo, hi = np.nanquantile(
                    np.where(np.isfinite(ref), ref, np.nan), [1 / 3, 2 / 3], axis=0
                )
            valid = np.isfinite(cur)
            axes = tuple(range(len(lead)))
            n_out = valid.sum(axis=axes)
            below = np.where(valid, cur < lo, False).sum(axis=axes) / n_out
            above = np.where(valid, cur > hi, False).sum(axis=axes) / n_out
            near = 1.0 - below - above
            bad = (n_out == 0) | thin | ~np.isfinite(lo)
            for name, p, txt in (
                ("prob_below", below, "below the lower tercile"),
                ("prob_near", near, "between the terciles"),
                ("prob_above", above, "above the upper tercile"),
            ):
                out[f"{var}_{name}"] = field(
                    np.where(bad, np.nan, p),
                    "1",
                    f"share of {' x '.join(lead)} outcomes {txt} of {ref_years[0]}-{ref_years[1]}",
                )

    out = out.expand_dims(time=[np.datetime64(start, "ns")])
    for v in out.data_vars:
        out[v] = out[v].transpose("time", *[d for d in out[v].dims if d != "time"])
    bounds = np.array([[start, end + pd.Timedelta(days=1)]], dtype="datetime64[ns]")
    out = out.assign_coords(time_bounds=(("time", "nv"), bounds))
    out["time"].attrs.update(
        standard_name="time", long_name="first day of the window", bounds="time_bounds"
    )
    for v in out.data_vars:
        out[v].attrs.update(aggregation_period=f"{n_days} day")
    out.attrs.update(
        early_estimate_window=period,
        early_estimate_days=n_days,
        early_estimate_length=length or f"{n_days} day",
        early_estimate_sources="; ".join(sources),
        early_estimate_reference=f"{ref_years[0]}-{ref_years[1]}",
        early_estimate_history_years=f"{hist_years.min()}-{hist_years.max()} ({len(hist_years)} years)",
        data_interval=f"{n_days} day",
        weather_skills_source="early-estimate",
    )
    print(f"early estimate {period} ({n_days} days)", file=sys.stderr)
    for s in sources:
        print(f"  {s}", file=sys.stderr)
    print(
        f"  climatology {ref_years[0]}-{ref_years[1]} ({int(in_ref.sum())} years), rank among "
        f"{len(hist_years)} historical years + {y0}, SPI {spi}, POA offset {offset:g} mm",
        file=sys.stderr,
    )
    return out


if __name__ == "__main__":
    early_estimate()
