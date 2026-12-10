# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "cftime",
#   "numpy",
#   "pandas",
#   "scipy",
#   "xarray",
#   "zarr",
# ]
# ///
"""Composite a yearly or seasonal weather-skills Zarr over analog years against its climatology."""

from __future__ import annotations

import re
import sys

from weather_skills_core import Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

# Source -> output:
#   input  one value per year on `time` (a season's total, mean or index; --month picks one
#          calendar month of a monthly series, e.g. February of SPI-3 for DJF).
#   output per cell: composite over the analog years, the reference mean and terciles /
#          quintiles, how often the analogs fell in each, and two significance tests
#          (Magadzire et al. 2026):
#          - Wilcoxon-Mann-Whitney: analog years against every other year.
#          - Bootstrap: the composite anomaly against --bootstrap composites of random years,
#            after an optional Theil-Sen detrend, so a trend alone does not make it robust.

_CHUNK = 20_000  # cells per chunk in the detrend and bootstrap


def parse_years(spec) -> list[int]:
    """Years from '1982 1997', '1982,1997', '1981-1985' or repeated flags."""
    items = spec if isinstance(spec, list) else [spec]
    years: list[int] = []
    for item in items:
        for tok in re.split(r"[,\s]+", str(item).strip()):
            if not tok:
                continue
            m = re.fullmatch(r"(\d{4})(?:-(\d{4}))?", tok)
            if not m:
                raise UsageError(f"--years: cannot read {tok!r}; use YYYY, YYYY-YYYY or a list.")
            lo = int(m.group(1))
            hi = int(m.group(2) or lo)
            if hi < lo:
                raise UsageError(f"--years {tok}: the first year is after the last.")
            years.extend(range(lo, hi + 1))
    return sorted(set(years))


def theil_sen_detrend(values, years):
    """Remove each column's Theil-Sen trend in year, keeping its median level. NaN-aware."""
    import numpy as np

    x = np.asarray(years, dtype=float)
    i, j = np.triu_indices(len(x), k=1)
    dx = x[j] - x[i]
    out = np.empty_like(values)
    for c0 in range(0, values.shape[1], _CHUNK):
        v = values[:, c0 : c0 + _CHUNK]
        with np.errstate(invalid="ignore"):
            slope = np.nanmedian((v[j] - v[i]) / dx[:, None], axis=0)
        slope = np.where(np.isfinite(slope), slope, 0.0)
        out[:, c0 : c0 + _CHUNK] = v - slope * (x[:, None] - np.median(x))
    return out


def bootstrap_p(values, analog_mask, n_boot: int, seed: int):
    """Two-sided p: share of random-year composites at least as far from the mean."""
    import numpy as np

    rng = np.random.default_rng(seed)
    k = int(analog_mask.sum())
    n = values.shape[0]
    picks = np.stack([rng.choice(n, size=k, replace=False) for _ in range(n_boot)])
    out = np.full(values.shape[1], np.nan)
    chunk = max(1, 2**24 // (n_boot * k))  # v[picks] holds n_boot * k * chunk values
    for c0 in range(0, values.shape[1], chunk):
        v = values[:, c0 : c0 + chunk]
        mean = np.nanmean(v, axis=0)
        obs = np.abs(np.nanmean(v[analog_mask], axis=0) - mean)
        boot = np.abs(np.nanmean(v[picks], axis=1) - mean)  # (n_boot, cells)
        out[c0 : c0 + chunk] = (np.sum(boot >= obs - 1e-12, axis=0) + 1) / (n_boot + 1)
    return out


def composite_stats(values, years, analogs, ref_mask, n_boot, seed, detrend):
    """Statistics for one variable; ``values`` is (year, cells)."""
    import numpy as np
    from scipy.stats import mannwhitneyu

    analog = np.isin(years, analogs)
    ref = values[ref_mask]
    a = values[analog]
    with np.errstate(invalid="ignore", divide="ignore"):
        clim = np.nanmean(ref, axis=0)
        comp = np.nanmean(a, axis=0)
        t33, t67 = np.nanquantile(ref, [1 / 3, 2 / 3], axis=0)
        q20, q80 = np.nanquantile(ref, [0.2, 0.8], axis=0)
        n_a = np.sum(np.isfinite(a), axis=0)
        freq = {
            "lower_tercile": np.sum(a < t33, axis=0) / n_a,
            "upper_tercile": np.sum(a > t67, axis=0) / n_a,
            "lower_quintile": np.sum(a < q20, axis=0) / n_a,
            "upper_quintile": np.sum(a > q80, axis=0) / n_a,
        }
        middle = 1 - freq["lower_tercile"] - freq["upper_tercile"]
        stack = np.stack([freq["lower_tercile"], middle, freq["upper_tercile"]])
        dominant = np.argmax(np.nan_to_num(stack, nan=-1), axis=0).astype("float32") - 1
        dominant[n_a == 0] = np.nan
        percent = np.where(clim != 0, 100 * comp / clim, np.nan)

    others = values[~analog]
    p_wmw = np.full(values.shape[1], np.nan)
    ok = (n_a >= 2) & (np.sum(np.isfinite(others), axis=0) >= 2)
    if ok.any():
        with np.errstate(invalid="ignore", divide="ignore"):
            res = mannwhitneyu(
                a[:, ok], others[:, ok], axis=0, alternative="two-sided", nan_policy="omit"
            )
        p_wmw[ok] = np.asarray(res.pvalue, dtype=float)

    out = {
        "composite": comp,
        "climatology_mean": clim,
        "anomaly": comp - clim,
        "percent_of_average": percent,
        **{f"frequency_{k}": v for k, v in freq.items()},
        "dominant_tercile": dominant,
        "p_wilcoxon": p_wmw,
        "analog_count": n_a.astype("float32"),
    }
    if n_boot > 0:
        series = theil_sen_detrend(values, years) if detrend else values
        out["p_bootstrap"] = bootstrap_p(series, analog, n_boot, seed)
    return out


_ATTRS = {
    "composite": ("mean over the analog years", None),
    "climatology_mean": ("mean over the reference years", None),
    "anomaly": ("composite minus the reference mean", "delta"),
    "percent_of_average": ("composite as a percentage of the reference mean", "%"),
    "frequency_lower_tercile": ("share of analog years below the reference lower tercile", "1"),
    "frequency_upper_tercile": ("share of analog years above the reference upper tercile", "1"),
    "frequency_lower_quintile": ("share of analog years below the reference 20th percentile", "1"),
    "frequency_upper_quintile": ("share of analog years above the reference 80th percentile", "1"),
    "dominant_tercile": ("most frequent tercile of the analogs: -1 lower, 0 middle, 1 upper", "1"),
    "p_wilcoxon": ("two-sided Wilcoxon-Mann-Whitney p, analog years against the others", "1"),
    "p_bootstrap": ("two-sided bootstrap p of the composite anomaly against random years", "1"),
    "analog_count": ("analog years with a value", "1"),
}

_DELTA = {"degree_Celsius": "delta_degC", "degC": "delta_degC", "K": "K", "kelvin": "K"}


def _units(kind, units):
    if kind is None:
        return units or "1"
    if kind == "delta":
        return _DELTA.get(units, units or "1")
    return kind


def _yearly(ds, month):
    """Select one value per year; returns (dataset on `year`, years)."""
    import numpy as np
    import pandas as pd

    times = pd.DatetimeIndex(ds["time"].values)
    if month is not None:
        keep = np.nonzero(times.month == month)[0]
        if keep.size == 0:
            raise UsageError(f"--month {month}: no time step falls in that month.")
        ds = ds.isel(time=keep)
        times = times[keep]
    if len(set(times.year)) != len(times):
        raise UsageError(
            "the input has more than one value per year; pick one calendar month with --month "
            "(e.g. --month 2 for SPI-3 in DJF) or aggregate the season first."
        )
    years = times.year.to_numpy()
    return ds.assign_coords(time=years).rename(time="year"), years


@weather_skill(name="analog-composite", version=_SKILL_VERSION)
@weather_skill.argument(
    "-i",
    "--input",
    type=Dataset("any"),
    required=True,
    help="Zarr with one value per year on time (or --month of a monthly series).",
)
@weather_skill.argument(
    "--variable", "-v", action="append", help="Variables. Default: all on time."
)
@weather_skill.argument(
    "--years",
    action="append",
    required=True,
    help="Analog years: '1982 1997 2015', '1982,1997' or 1981-1985; repeatable.",
)
@weather_skill.argument(
    "--year-offset",
    type=int,
    default=0,
    help="Add to every --years value (1 maps an El Niño's onset year to its DJF). Default: 0.",
)
@weather_skill.argument(
    "--month", type=int, help="Use only time steps in this calendar month (1-12). Default: all."
)
@weather_skill.argument(
    "--reference", help="Reference years YYYY-YYYY for the climatology. Default: every year."
)
@weather_skill.argument(
    "--bootstrap",
    type=int,
    default=500,
    help="Random-year composites for p_bootstrap; 0 skips it. Default: 500.",
)
@weather_skill.argument(
    "--no-detrend",
    action="store_true",
    help="Bootstrap the raw values instead of Theil-Sen detrended ones.",
)
@weather_skill.argument("--seed", type=int, default=0, help="Bootstrap random seed. Default: 0.")
def analog_composite(
    ds,
    output,
    variable,
    years,
    year_offset,
    month,
    reference,
    bootstrap,
    no_detrend,
    seed,
    **kwargs,
):
    """Composite a yearly or seasonal weather-skills Zarr over analog years against its climatology."""
    import numpy as np
    import xarray as xr
    from weather_skills_core.units import dequantify_dataset

    if "time" not in ds.dims:
        raise UsageError("the input has no time dim.")
    if month is not None and not 1 <= month <= 12:
        raise UsageError("--month must be 1-12.")
    if bootstrap < 0:
        raise UsageError("--bootstrap must be >= 0.")
    if isinstance(variable, str):
        variable = [variable]
    timed = [v for v in ds.data_vars if "time" in ds[v].dims]
    names = list(dict.fromkeys(variable)) if variable else timed
    bad = [v for v in names if v not in timed]
    if bad or not names:
        raise UsageError(
            f"{bad or 'no variable'} not found with a time dim; time variables: {timed}."
        )

    ds = dequantify_dataset(ds[names]).reset_coords(drop=True)
    ds, all_years = _yearly(ds, month)
    analogs = [y + year_offset for y in parse_years(years)]
    absent = [y for y in analogs if y not in all_years]
    if absent:
        raise UsageError(
            f"analog year(s) {absent} are not in the input ({all_years.min()}-{all_years.max()})."
            + (" Check --year-offset." if year_offset else "")
        )
    if len(analogs) < 2:
        raise UsageError("give at least two analog years.")
    if reference:
        ref = parse_years(reference)
        ref_mask = np.isin(all_years, ref)
        if ref_mask.sum() < 5:
            raise UsageError(f"--reference {reference} holds fewer than 5 input years.")
        ref_label = f"{min(ref)}-{max(ref)}"
    else:
        ref_mask = np.ones(len(all_years), dtype=bool)
        ref_label = f"{all_years.min()}-{all_years.max()}"
    if len(all_years) - len(analogs) < 2:
        raise UsageError("too few non-analog years to compare the analogs against.")
    if bootstrap and len(analogs) >= len(all_years):
        raise UsageError("the bootstrap needs more years than analogs; pass --bootstrap 0.")

    out = xr.Dataset()
    for var in names:
        da = ds[var].transpose("year", ...)
        space_dims = da.dims[1:]
        shape = da.shape[1:]
        values = da.values.reshape(len(all_years), -1).astype("float64")
        stats = composite_stats(
            values, all_years, analogs, ref_mask, bootstrap, seed, not no_detrend
        )
        units = ds[var].attrs.get("units", "")
        coords = {d: da[d] for d in space_dims if d in da.coords}
        for key, arr in stats.items():
            long_name, kind = _ATTRS[key]
            out[f"{var}_{key}"] = xr.DataArray(
                np.asarray(arr, dtype="float32").reshape(shape),
                dims=space_dims,
                coords=coords,
                attrs={"long_name": f"{var}: {long_name}", "units": _units(kind, units)},
            )

    out.attrs.update(
        analog_years=" ".join(str(y) for y in analogs),
        reference_period=ref_label,
        composite_month=month if month is not None else "all",
        bootstrap_samples=bootstrap,
        bootstrap_detrended=int(bool(bootstrap) and not no_detrend),
    )
    print(
        f"composite of {len(analogs)} analog year(s) {' '.join(map(str, analogs))} against "
        f"{ref_label} ({int(ref_mask.sum())} years), {', '.join(names)}",
        file=sys.stderr,
    )
    return out


if __name__ == "__main__":
    analog_composite()
