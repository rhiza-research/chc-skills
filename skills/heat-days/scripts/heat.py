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
"""Count hot days, hot-spell days and Excess Heat Factor heatwave days from daily temperature."""

from __future__ import annotations

import re
import sys
import warnings

from weather_skills_core import Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

TMAX_NAMES = (
    "tmax",
    "tasmax",
    "tx",
    "mx2t",
    "t2m_max",
    "temperature_2m_max",
    "maximum_temperature",
)
TMIN_NAMES = (
    "tmin",
    "tasmin",
    "tn",
    "mn2t",
    "t2m_min",
    "temperature_2m_min",
    "minimum_temperature",
)
DEFAULT_THRESHOLDS = (30.0, 35.0)
EHF_SEVERE, EHF_EXTREME = 1.0, 3.0  # EHF / EHF85 (Nairn and Fawcett 2015)
MAX_BLOCK = 20_000_000  # values per processing block


# --- inputs -------------------------------------------------------------------------------


def _find(ds, name, candidates, label, required=True):
    if name:
        if name not in ds:
            raise UsageError(
                f"{label} variable {name!r} is not in the input ({', '.join(ds.data_vars)})."
            )
        return name
    for cand in candidates:
        if cand in ds:
            return cand
    if required:
        raise UsageError(
            f"no {label} variable found (tried {', '.join(candidates)}); name it with "
            f"--{label}-var. The input has: {', '.join(ds.data_vars)}."
        )
    return None


def _to_degc(da):
    from weather_skills_core.units import ureg

    units = str(da.attrs.get("units", "")).strip()
    if not units:
        raise UsageError(f"{da.name} has no units; expected a temperature (degC or K).")
    try:
        zero = ureg.Quantity(0.0, units).to("degC").magnitude
        one = ureg.Quantity(1.0, units).to("degC").magnitude
    except Exception as exc:  # pint raises several error types for non-temperatures
        raise UsageError(f"{da.name} has units {units!r}, not a temperature.") from exc
    out = da * (one - zero) + zero
    return out.astype("float32").assign_attrs(units="degC")


def _axis(da):
    """Name of the day axis and the valid date of each step along it."""

    if "step" in da.dims:
        if "time" in da.dims and da.sizes["time"] > 1:
            raise UsageError(
                "the input has several inits; select one (select --time) or turn leads into "
                "dates with step-to-time first."
            )
        init = da["time"].values.ravel()[0]
        return "step", (init + da["step"].values).astype("datetime64[ns]")
    if "time" not in da.dims:
        raise UsageError("the input needs a daily time (or step) dimension.")
    return "time", da["time"].values.astype("datetime64[ns]")


def _check_daily(dates, label):
    import numpy as np

    if dates.size > 1:
        steps = np.diff(dates).astype("timedelta64[h]").astype(int)
        if (steps <= 0).any() or (steps % 24 != 0).any():
            raise UsageError(
                f"{label} must be daily values in date order (got steps of {sorted(set(steps))} h)."
            )


def _parse_years(text):
    if text is None:
        return None
    match = re.fullmatch(r"(\d{4})-(\d{4})", text.strip())
    if not match or int(match.group(1)) > int(match.group(2)):
        raise UsageError(f"--reference-years must be YYYY-YYYY, got {text!r}.")
    return int(match.group(1)), int(match.group(2))


def _noleap_doy(dates):
    import numpy as np
    import pandas as pd

    t = pd.DatetimeIndex(dates)
    doy = t.day_of_year.values - ((t.is_leap_year) & (t.month > 2)).astype(int)
    doy[(t.month == 2) & (t.day == 29)] = 59
    return np.asarray(doy)


def _daily_grid(values, dates):
    """Put (time, cells) values on a gap-free daily axis; missing days become NaN."""
    import numpy as np

    days = ((dates - dates[0]).astype("timedelta64[D]")).astype(int)
    full = np.full((days[-1] + 1, *values.shape[1:]), np.nan, dtype="float32")
    full[days] = values
    full_dates = dates[0] + np.arange(days[-1] + 1).astype("timedelta64[D]")
    return full, full_dates


def _stack_cells(da, axis, extra, spatial):
    """(axis, extra..., cell): spatial dims stacked into one ``cell`` dim, read lazily."""
    da = da.transpose(axis, *extra, *spatial)
    if spatial:
        return da.stack(cell=spatial)
    return da.expand_dims("cell", axis=-1)


def _block(da, c0, c1, n_extra):
    """Load cells c0:c1 of a stacked array as float32 (axis, extra, cells)."""
    values = da.isel(cell=slice(c0, c1)).values
    return values.reshape(values.shape[0], n_extra, c1 - c0).astype("float32")


# --- statistics ---------------------------------------------------------------------------


def nanquantile(sample, q):
    """Quantile ``q`` (0-1) along axis 0 ignoring NaN, linear interpolation; fast for many cells."""
    import numpy as np

    s = np.sort(sample, axis=0)  # NaN sorts last
    n = np.isfinite(s).sum(axis=0)
    pos = q * (np.maximum(n, 1) - 1)
    lo = np.floor(pos).astype(int)
    hi = np.minimum(lo + 1, np.maximum(n - 1, 0))
    frac = pos - lo
    vlo = np.take_along_axis(s, lo[None], axis=0)[0]
    vhi = np.take_along_axis(s, hi[None], axis=0)[0]
    out = vlo + (vhi - vlo) * frac
    return np.where(n > 0, out, np.nan).astype("float32")


def calendar_thresholds(ref, ref_doy, doys, q, window):
    """Per-cell quantile for each wanted day of year, pooling days within window // 2."""
    import numpy as np

    half = window // 2
    out = {}
    for d in np.unique(doys):
        dist = np.abs(ref_doy - d)
        dist = np.minimum(dist, 365 - dist)
        out[int(d)] = nanquantile(ref[dist <= half], q)
    return np.stack([out[int(d)] for d in doys])


def run_lengths(flag):
    """Length of the run of True each element belongs to (0 where False); NaN breaks runs."""
    import numpy as np

    n = flag.shape[0]
    fwd = np.zeros(flag.shape, dtype="int32")
    bwd = np.zeros(flag.shape, dtype="int32")
    for t in range(n):
        fwd[t] = (fwd[t - 1] + 1) * flag[t] if t else flag[t]
    for t in range(n - 1, -1, -1):
        bwd[t] = (bwd[t + 1] + 1) * flag[t] if t < n - 1 else flag[t]
    return np.where(flag, fwd + bwd - 1, 0)


def _rolling_mean(x, n, offset):
    """Mean of x[t+offset .. t+offset+n-1] for each t; NaN where any value is missing or outside."""
    import numpy as np

    nt = x.shape[0]
    out = np.full(x.shape, np.nan, dtype="float32")
    missing = ~np.isfinite(x)
    zero = np.zeros((1, *x.shape[1:]))
    csum = np.concatenate([zero, np.cumsum(np.where(missing, 0.0, x), axis=0, dtype="float64")])
    cmiss = np.concatenate([zero, np.cumsum(missing, axis=0)])
    for t in range(nt):
        a, b = t + offset, t + offset + n
        if a < 0 or b > nt:
            continue
        mean = (csum[b] - csum[a]) / n
        out[t] = np.where(cmiss[b] - cmiss[a] > 0, np.nan, mean)
    return out


def excess_heat_factor(dmt, t95):
    """EHF for the three-day period starting on each day (Nairn and Fawcett 2015, eq. 3)."""
    import numpy as np

    m3 = _rolling_mean(dmt, 3, 0)
    m30 = _rolling_mean(dmt, 30, -30)
    sig = m3 - t95
    accl = m3 - m30
    return sig * np.maximum(1.0, accl)


def heatwave_day_max(ehf):
    """For each day, the largest EHF of the three-day periods containing it (NaN if none known)."""
    import numpy as np

    stack = np.stack([ehf, np.roll(ehf, 1, axis=0), np.roll(ehf, 2, axis=0)])
    stack[1, :1] = np.nan
    stack[2, :2] = np.nan
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmax(stack, axis=0)


# --- skill --------------------------------------------------------------------------------


@weather_skill(name="heat-days", version=_SKILL_VERSION)
@weather_skill.argument("-i", "--input", type=Dataset("any"), required=True)
@weather_skill.argument(
    "--start-time", help="First day counted, YYYY-MM-DD. Default: first day of input."
)
@weather_skill.argument(
    "--end-time", help="Last day counted, YYYY-MM-DD. Default: last day of input."
)
@weather_skill.argument(
    "--tmax-var", help="Daily maximum temperature variable. Default: tmax, tasmax, ..."
)
@weather_skill.argument(
    "--tmin-var", help="Daily minimum temperature variable (for EHF). Default: tmin, tasmin, ..."
)
@weather_skill.argument(
    "--threshold",
    type=float,
    action="append",
    help="Fixed Tmax threshold in degC; repeat for several. Default: 30 and 35.",
)
@weather_skill.argument(
    "--reference",
    type=Dataset("any"),
    help="Multi-year daily Zarr on the same cells: percentile thresholds and the EHF climatology.",
)
@weather_skill.argument(
    "--reference-years", help="Years of --reference to use, YYYY-YYYY. Default: all."
)
@weather_skill.argument(
    "--percentile",
    type=float,
    default=90.0,
    help="Calendar-day Tmax percentile for hot days. Default: 90.",
)
@weather_skill.argument(
    "--window-days",
    type=int,
    default=15,
    help="Days pooled around each calendar day for the percentile. Default: 15.",
)
@weather_skill.argument(
    "--min-run",
    type=int,
    default=3,
    help="Hot days in a row that make a hot spell. Default: 3.",
)
@weather_skill.argument(
    "--daily", action="store_true", help="Write the daily flags instead of counts."
)
def heat_days(
    ds,
    start_time,
    end_time,
    tmax_var,
    tmin_var,
    threshold,
    reference,
    reference_years,
    percentile,
    window_days,
    min_run,
    daily,
    **kwargs,
):
    """Count hot days, hot-spell days and Excess Heat Factor heatwave days from daily temperature."""
    import numpy as np
    import xarray as xr
    from weather_skills_core.units import dequantify_dataset

    if not 0 < percentile < 100:
        raise UsageError("--percentile must be between 0 and 100.")
    if window_days < 1 or min_run < 1:
        raise UsageError("--window-days and --min-run must be >= 1.")
    years = _parse_years(reference_years)
    if years is not None and reference is None:
        raise UsageError("--reference-years needs --reference.")
    thresholds = sorted(set(threshold)) if threshold else list(DEFAULT_THRESHOLDS)

    ds = dequantify_dataset(ds)
    tx_name = _find(ds, tmax_var, TMAX_NAMES, "tmax")
    tn_name = _find(ds, tmin_var, TMIN_NAMES, "tmin", required=False)
    tx = _to_degc(ds[tx_name])
    tn = _to_degc(ds[tn_name]) if tn_name else None
    axis, dates = _axis(tx)
    _check_daily(dates, "the input")
    if "time" in tx.dims and axis == "step":
        tx = tx.isel(time=0, drop=True)
        tn = tn.isel(time=0, drop=True) if tn is not None else None

    ref_tx = ref_tn = ref_dates = None
    if reference is not None:
        reference = dequantify_dataset(reference)
        ref_tx = _to_degc(reference[_find(reference, tmax_var, TMAX_NAMES, "tmax")])
        rn = _find(reference, tmin_var, TMIN_NAMES, "tmin", required=False)
        ref_tn = _to_degc(reference[rn]) if rn else None
        if "time" not in ref_tx.dims or "step" in ref_tx.dims:
            raise UsageError("--reference must be an observed daily record on a time dimension.")
        ref_dates = ref_tx["time"].values.astype("datetime64[ns]")
        _check_daily(ref_dates, "--reference")
        if years is not None:
            yr = ref_dates.astype("datetime64[Y]").astype(int) + 1970
            keep = (yr >= years[0]) & (yr <= years[1])
            if not keep.any():
                raise UsageError("--reference has no days in --reference-years.")
            ref_tx, ref_dates = ref_tx.isel(time=keep), ref_dates[keep]
            ref_tn = ref_tn.isel(time=keep) if ref_tn is not None else None
    else:
        print(
            "WARNING: no --reference: only fixed-threshold counts are written (hot days, hot "
            "spells and EHF need a climatology).",
            file=sys.stderr,
        )
    do_ehf = tn is not None and ref_tn is not None
    if reference is not None and not do_ehf:
        print(
            "NOTE: EHF heatwave days need daily tmin in both the input and --reference.",
            file=sys.stderr,
        )

    # Spatial cells are the dims other than the day axis and ensemble-type dims.
    extra = [d for d in tx.dims if d != axis and d in ("number", "member", "realization", "model")]
    spatial = [d for d in tx.dims if d not in (axis, *extra)]
    if ref_tx is not None:
        ref_spatial = [d for d in ref_tx.dims if d != "time"]
        if sorted(ref_spatial) != sorted(spatial):
            raise UsageError(f"--reference has cells on {ref_spatial}, the input on {spatial}.")
        for d in spatial:
            if d in tx.coords and d in ref_tx.coords:
                a, b = tx[d].values, ref_tx[d].values
                same = a.shape == b.shape and (
                    np.allclose(a, b, atol=1e-4)
                    if np.issubdtype(a.dtype, np.number)
                    else (a == b).all()
                )
                if not same:
                    raise UsageError(
                        f"--reference is on other {d} values than the input; put both on one grid "
                        "first (coarsen --like)."
                    )

    # Count window along the day axis.
    first = np.datetime64(start_time, "ns") if start_time else dates[0]
    last = np.datetime64(end_time, "ns") if end_time else dates[-1]
    in_window = (dates >= first) & (dates <= last)
    if not in_window.any():
        raise UsageError("no input days between --start-time and --end-time.")
    if do_ehf and (first - dates[0]) < np.timedelta64(30, "D"):
        print(
            "WARNING: EHF needs the 30 days before each day; give the input at least 30 days "
            "before --start-time, or the first days' EHF is NaN.",
            file=sys.stderr,
        )

    tx_a = _stack_cells(tx, axis, extra, spatial)
    tn_a = _stack_cells(tn, axis, extra, spatial) if tn is not None else None
    ref_tx_a = _stack_cells(ref_tx, "time", [], spatial) if ref_tx is not None else None
    ref_tn_a = _stack_cells(ref_tn, "time", [], spatial) if ref_tn is not None else None
    n_extra = int(np.prod([tx.sizes[d] for d in extra])) if extra else 1
    shape_sp = [tx.sizes[d] for d in spatial]
    n_cells = int(np.prod(shape_sp)) if spatial else 1
    doys = _noleap_doy(dates)
    ref_doy = _noleap_doy(ref_dates) if ref_dates is not None else None
    # Rows per block: keep the reference (or input) block under MAX_BLOCK values.
    depth = max(len(dates) * n_extra, len(ref_dates) if ref_dates is not None else 0)
    block = max(1, MAX_BLOCK // max(depth, 1))

    names = [f"days_above_{t:g}".replace(".", "p").replace("-", "minus") for t in thresholds]
    results = {}

    def put(name, arr):
        results.setdefault(name, []).append(arr)

    for c0 in range(0, n_cells, block):
        c1 = min(n_cells, c0 + block)
        x = _block(tx_a, c0, c1, n_extra)
        finite = np.isfinite(x)
        w = in_window[:, None, None]
        stats = {}
        for t, name in zip(thresholds, names, strict=True):
            stats[name] = x > t
        if ref_tx is not None:
            r = _block(ref_tx_a, c0, c1, 1)[:, 0]
            thr = calendar_thresholds(
                r.astype("float32"), ref_doy, doys, percentile / 100.0, window_days
            )
            hot = x > thr[:, None, :]
            runs = run_lengths(hot & finite)
            stats["hot_days"] = hot
            stats["hot_spell_days"] = runs >= min_run
            stats["_run"] = runs
        if do_ehf:
            dmt = 0.5 * (x + _block(tn_a, c0, c1, n_extra))
            rtx = r
            rtn = _block(ref_tn_a, c0, c1, 1)[:, 0]
            rdmt = (0.5 * (rtx + rtn)).astype("float32")
            t95 = nanquantile(rdmt, 0.95)
            full, _ = _daily_grid(rdmt, ref_dates)
            ref_ehf = excess_heat_factor(full, t95)
            pos = np.where(ref_ehf > 0, ref_ehf, np.nan)
            ehf85 = nanquantile(pos, 0.85)
            ehf = excess_heat_factor(dmt, t95[None])
            day_max = heatwave_day_max(ehf)
            sev = day_max / ehf85[None, None]
            known = np.isfinite(day_max)
            stats["ehf_heatwave_days"] = day_max > 0
            stats["ehf_severe_days"] = sev >= EHF_SEVERE
            stats["ehf_extreme_days"] = sev >= EHF_EXTREME
            stats["_ehf"] = ehf
            stats["_ehf_known"] = known
            stats["_sev"] = np.where(day_max > 0, sev, 0.0)

        if daily:
            for name, flag in stats.items():
                if name.startswith("_"):
                    continue
                arr = np.where(finite, flag, np.nan).astype("float32")
                if name.startswith("ehf_"):
                    arr = np.where(stats["_ehf_known"], flag, np.nan).astype("float32")
                put(name, arr[in_window])
            if do_ehf:
                put("ehf", stats["_ehf"][in_window])
                put(
                    "ehf_severity",
                    np.where(stats["_ehf_known"], stats["_sev"], np.nan)[in_window].astype(
                        "float32"
                    ),
                )
            continue

        valid = (finite & w).sum(axis=0)
        put("valid_days", np.where(valid > 0, valid, np.nan).astype("float32"))
        for name, flag in stats.items():
            if name.startswith("_"):
                continue
            ok = finite
            if name.startswith("ehf_"):
                ok = stats["_ehf_known"]
            count = (flag & ok & w).sum(axis=0).astype("float32")
            put(name, np.where((ok & w).any(axis=0), count, np.nan))
        if ref_tx is not None:
            runs = stats["_run"]
            spell = (runs >= min_run) & w
            start = spell & ~np.concatenate([np.zeros_like(spell[:1]), spell[:-1]], axis=0)
            put("hot_spells", np.where(valid > 0, start.sum(axis=0), np.nan).astype("float32"))
            longest = np.where(spell, runs, 0).max(axis=0)
            put("longest_hot_spell", np.where(valid > 0, longest, np.nan).astype("float32"))
            put(
                "tmax_threshold_mean",
                np.broadcast_to(
                    np.nanmean(np.where(w[:, 0], thr, np.nan), axis=0), (n_extra, c1 - c0)
                ).astype("float32"),
            )
        if do_ehf:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                put(
                    "ehf_max",
                    np.nanmax(np.where(w, stats["_ehf"], np.nan), axis=0).astype("float32"),
                )
            put("ehf_t95", np.broadcast_to(t95, (n_extra, c1 - c0)).astype("float32"))
            put("ehf85", np.broadcast_to(ehf85, (n_extra, c1 - c0)).astype("float32"))

    # Reassemble blocks and build the dataset.
    out_dims = ([axis] if daily else []) + extra + spatial
    coords = {d: tx[d] for d in out_dims if d in tx.coords}
    for c in tx.coords:  # keep 2-D or auxiliary spatial coords (e.g. station lat/lon)
        if c not in coords and set(tx[c].dims) <= set(out_dims):
            coords[c] = tx[c]
    if daily:
        coords[axis] = tx[axis].values[in_window]
    shape = ([int(in_window.sum())] if daily else []) + [tx.sizes[d] for d in extra] + shape_sp
    data = {}
    for name, parts in results.items():
        arr = np.concatenate(parts, axis=-1).reshape(shape)
        data[name] = xr.DataArray(arr, dims=out_dims)
    out = xr.Dataset(data, coords=coords)
    if daily and axis == "step":
        out = out.assign_coords(
            time=tx["time"].values.ravel()[0] if "time" in tx.coords else dates[0]
        )

    span = f"{str(dates[in_window][0])[:10]} to {str(dates[in_window][-1])[:10]}"
    unit = "1" if daily else "day"
    for t, name in zip(thresholds, names, strict=True):
        out[name].attrs.update(units=unit, long_name=f"days with Tmax above {t:g} degC")
    meta = {
        "valid_days": ("day", "days with Tmax data"),
        "hot_days": (unit, f"days with Tmax above its calendar-day {percentile:g}th percentile"),
        "hot_spell_days": (unit, f"hot days in runs of {min_run} or more"),
        "hot_spells": ("1", f"runs of {min_run} or more hot days with a day in the period"),
        "longest_hot_spell": ("day", "length of the longest hot spell touching the period"),
        "tmax_threshold_mean": (
            "degC",
            f"mean calendar-day {percentile:g}th percentile of Tmax over the period",
        ),
        "ehf_heatwave_days": (unit, "days in a three-day period with positive Excess Heat Factor"),
        "ehf_severe_days": (unit, "heatwave days with EHF at or above EHF85 (severe or extreme)"),
        "ehf_extreme_days": (unit, "heatwave days with EHF at or above 3 x EHF85"),
        "ehf_max": (
            "K2",
            "largest Excess Heat Factor of the three-day periods starting in the period",
        ),
        "ehf_t95": ("degC", "95th percentile of daily mean temperature in the reference"),
        "ehf85": ("K2", "85th percentile of positive EHF in the reference"),
        "ehf": ("K2", "Excess Heat Factor of the three-day period starting on the day"),
        "ehf_severity": ("1", "largest EHF / EHF85 of the heatwave periods containing the day"),
    }
    for name, (u, ln) in meta.items():
        if name in out:
            out[name].attrs.update(units=u, long_name=ln)
    out.attrs.update(
        title="Hot days, hot spells and Excess Heat Factor heatwave days",
        count_period=span,
        tmax_variable=tx_name,
        references=(
            "Perkins, S. E. and Alexander, L. V. (2013), J. Climate 26; "
            "Nairn, J. R. and Fawcett, R. J. B. (2015), Int. J. Environ. Res. Public Health "
            "12: 227-253, doi:10.3390/ijerph120100227."
        ),
    )
    if ref_dates is not None:
        y0 = str(ref_dates[0])[:4]
        y1 = str(ref_dates[-1])[:4]
        out.attrs.update(
            reference_years=f"{y0}-{y1}", percentile=percentile, window_days=window_days
        )
    return out


if __name__ == "__main__":
    heat_days()
