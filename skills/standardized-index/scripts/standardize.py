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
"""Compute a standardized index (SPI, SPEI) from a monthly weather-skills Zarr."""

from __future__ import annotations

import sys

from weather_skills_core import Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

# Method (Farahmand & AghaKouchak 2015; Magadzire et al. 2026):
#   1. Optional accumulation: the mean over the --window months ending on each month
#      (SPI-3 = 3 months). The mean ranks the same as the total, so rates and amounts work.
#   2. For each calendar month and cell, the empirical probability of each value among the
#      reference years by Gringorten plotting positions, p = (i - 0.44) / (n + 0.12), with i
#      the value's rank (ties averaged). A value from outside the reference years is ranked
#      as if added to them.
#   3. The index is the standard normal quantile of p.
# By default no distribution is fitted, so the index has the same meaning for rainfall, P - ETo,
# temperature or soil moisture.
#
# --distribution gamma is the classic SPI (McKee et al. 1993), as in the CHC Early
# Estimates: per calendar month and cell, a two-parameter gamma fitted by maximum
# likelihood to the reference years' positive values (location 0), mixed with the share
# of zeros q: H(x) = q + (1 - q) G(x). The index is the standard normal quantile of H(x).

GRINGORTEN_A = 0.44


def _parse_years(spec: str | None):
    if not spec:
        return None
    try:
        a, b = spec.split("-", 1) if "-" in spec else (spec, spec)
        lo, hi = int(a), int(b)
    except ValueError:
        raise UsageError(f"--reference takes YYYY-YYYY; got {spec!r}.") from None
    if lo > hi:
        raise UsageError(f"--reference {spec}: the first year is after the last.")
    return lo, hi


def _monthly(ds):
    """Put the time axis on month starts and fill missing months with NaN.

    Returns the filled dataset and the month starts the input had.
    """
    import numpy as np
    import pandas as pd

    times = pd.DatetimeIndex(ds["time"].values)
    if len(times) < 2:
        raise UsageError("the input needs at least two time steps.")
    months = times.year * 12 + times.month
    if np.any(np.diff(months) < 1):
        raise UsageError(
            "standardized-index needs at most one value per month; aggregate daily or dekadal "
            "data first: aggregate-temporal --period monthly."
        )
    starts = pd.DatetimeIndex([pd.Timestamp(t.year, t.month, 1) for t in times])
    ds = ds.assign_coords(time=starts.values)
    full = pd.date_range(starts[0], starts[-1], freq="MS")
    return ds.reindex(time=full.values), starts


def gringorten_index(values, ref_mask):
    """Standardized index along axis 0 of ``values`` (one calendar month, years first).

    ``ref_mask`` marks the reference years. NaN stays NaN.
    """
    import numpy as np
    from scipy.stats import norm

    ref = values[ref_mask]  # (n_ref, ...)
    n_ref = np.isfinite(ref).sum(axis=0)
    out = np.full(values.shape, np.nan, dtype="float32")
    for k in range(values.shape[0]):
        x = values[k]
        less = np.sum(ref < x, axis=0)
        equal = np.sum(ref == x, axis=0)
        if ref_mask[k]:
            # x is one of the reference values: average rank among its ties.
            n = n_ref
            rank = less + (equal + 1) / 2.0
        else:
            # Ranked as if added to the reference sample.
            n = n_ref + 1
            rank = less + (equal + 2) / 2.0
        with np.errstate(invalid="ignore", divide="ignore"):
            p = (rank - GRINGORTEN_A) / (n + 1 - 2 * GRINGORTEN_A)
        z = norm.ppf(p).astype("float32")
        z[~np.isfinite(x)] = np.nan
        out[k] = z
    return out, n_ref


# Probabilities are clipped to this distance from 0 and 1 (|index| <= 4.75).
P_CLIP = 1e-6


def gamma_fit(ref):
    """Maximum-likelihood gamma shape and scale along axis 0, plus the share of zeros.

    ``ref`` holds the reference values (NaN = missing). Returns ``(alpha, beta, q, n)``
    with NaN where fewer than 3 positive values differ.
    """
    import numpy as np
    from scipy.special import digamma, polygamma

    finite = np.isfinite(ref)
    n = finite.sum(axis=0)
    pos = finite & (ref > 0)
    n_pos = pos.sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        q = np.where(n > 0, (finite & (ref == 0)).sum(axis=0) / n, np.nan)
        safe = np.where(pos, ref, 1.0)
        mean = np.where(pos, ref, 0.0).sum(axis=0) / n_pos
        a_stat = np.log(mean) - np.where(pos, np.log(safe), 0.0).sum(axis=0) / n_pos
        ok = (n_pos >= 3) & (a_stat > 1e-12)
        a_stat = np.where(ok, a_stat, 1.0)
        # Thom (1958) estimate, then Newton steps on ln(a) - digamma(a) = A.
        alpha = (1 + np.sqrt(1 + 4 * a_stat / 3)) / (4 * a_stat)
        for _ in range(8):
            f = np.log(alpha) - digamma(alpha) - a_stat
            alpha = np.maximum(alpha - f / (1 / alpha - polygamma(1, alpha)), 1e-6)
        alpha = np.where(ok, alpha, np.nan)
        beta = mean / alpha
    return alpha, beta, q, n


def gamma_index(values, ref_mask):
    """Gamma SPI along axis 0 of ``values`` (one calendar month, years first).

    Fitted on the reference years only. NaN stays NaN. Negative values exit 2.
    """
    import numpy as np
    from scipy.special import gammainc, ndtri

    ref = values[ref_mask]
    if np.nanmin(np.where(np.isfinite(ref), ref, np.inf), initial=np.inf) < 0:
        raise UsageError(
            "--distribution gamma needs values >= 0 (rainfall); use --distribution "
            "empirical for SPEI or anomalies."
        )
    alpha, beta, q, n_ref = gamma_fit(ref)
    with np.errstate(invalid="ignore", divide="ignore"):
        g = gammainc(alpha, np.maximum(values, 0) / beta)
        p = q + (1 - q) * g
        z = ndtri(np.clip(p, P_CLIP, 1 - P_CLIP)).astype("float32")
    z[~np.isfinite(values) | ~np.isfinite(np.broadcast_to(alpha, values.shape))] = np.nan
    return z, n_ref


def _variables(ds, variable) -> list[str]:
    if isinstance(variable, str):
        variable = [variable]
    timed = [v for v in ds.data_vars if "time" in ds[v].dims]
    if not variable:
        if not timed:
            raise UsageError("no data variable has a time dim.")
        return timed
    bad = [v for v in variable if v not in timed]
    if bad:
        raise UsageError(f"{bad} not found with a time dim; time variables: {timed}.")
    return list(dict.fromkeys(variable))


@weather_skill(name="standardized-index", version=_SKILL_VERSION)
@weather_skill.argument(
    "-i",
    "--input",
    type=Dataset("any"),
    required=True,
    help="Monthly (or one-per-year seasonal) Zarr with a time dim.",
)
@weather_skill.argument(
    "--variable", "-v", action="append", help="Variables. Default: all on time."
)
@weather_skill.argument(
    "--window",
    type=int,
    default=1,
    help="Accumulation window in months (SPI-3 = 3). Default: 1.",
)
@weather_skill.argument(
    "--reference", help="Reference years YYYY-YYYY, e.g. 1991-2020. Default: every year."
)
@weather_skill.argument(
    "--min-years",
    type=int,
    default=20,
    help="Fewest reference values per month and cell; fewer gives NaN. Default: 20.",
)
@weather_skill.argument(
    "--distribution",
    choices=["empirical", "gamma"],
    default="empirical",
    help="empirical: Gringorten ranks, no fit (default). gamma: fitted gamma SPI (McKee).",
)
@weather_skill.argument(
    "--name", default="spi", help="Suffix of the output variables (VAR_NAME). Default: spi."
)
def standardized_index(
    ds, output, variable, window, reference, min_years, name, distribution="empirical", **kwargs
):
    """Compute a standardized index (SPI, SPEI) from a monthly weather-skills Zarr."""
    import numpy as np
    import pandas as pd
    import xarray as xr
    from weather_skills_core.units import dequantify_dataset

    if "time" not in ds.dims:
        raise UsageError("the input has no time dim.")
    if window < 1:
        raise UsageError("--window must be >= 1.")
    if min_years < 2:
        raise UsageError("--min-years must be >= 2.")
    if not name.isidentifier():
        raise UsageError(f"--name {name!r} must be a plain identifier such as spi or spei.")
    names = _variables(ds, variable)
    ds = dequantify_dataset(ds[names]).reset_coords(drop=True)
    ds, given = _monthly(ds)
    if window > 1:
        # Mean over the window ending on each month; a missing month makes it NaN.
        ds = ds.rolling(time=window, min_periods=window).mean()

    times = pd.DatetimeIndex(ds["time"].values)
    ref_years = _parse_years(reference) or (int(times.year.min()), int(times.year.max()))
    in_ref = (times.year >= ref_years[0]) & (times.year <= ref_years[1])
    if not in_ref.any():
        raise UsageError(
            f"--reference {ref_years[0]}-{ref_years[1]} is outside the data "
            f"({times.year.min()}-{times.year.max()})."
        )

    method = (
        "gamma distribution fitted by maximum likelihood, per month"
        if distribution == "gamma"
        else "non-parametric, Gringorten plotting positions, per month"
    )
    out = xr.Dataset(coords=ds.coords)
    thin = 0
    for var in names:
        da = ds[var].transpose("time", ...)
        values = da.values.astype("float64")
        result = np.full(values.shape, np.nan, dtype="float32")
        for month in range(1, 13):
            idx = np.nonzero(times.month == month)[0]
            if idx.size == 0:
                continue
            index = gamma_index if distribution == "gamma" else gringorten_index
            z, n_ref = index(values[idx], in_ref[idx])
            few = n_ref < min_years
            thin = max(thin, int(np.sum(few)))
            z[:, few] = np.nan
            result[idx] = z
        out[f"{var}_{name}"] = xr.DataArray(
            result,
            dims=da.dims,
            coords=da.coords,
            attrs={
                "long_name": f"standardized {var} ({method.removesuffix(', per month')})",
                "distribution": distribution,
                "units": "1",
                "standardized_variable": var,
                "accumulation_months": window,
                "reference_period": f"{ref_years[0]}-{ref_years[1]}",
            },
        ).transpose(*ds[var].dims)

    # Keep the input's own months whose window is complete.
    keep = times.isin(given) & (np.arange(len(times)) >= window - 1)
    out = out.isel(time=np.nonzero(keep)[0])
    if out.sizes["time"] == 0:
        raise UsageError(f"no month has a full {window}-month window in the input.")
    if thin:
        print(
            f"  NaN where fewer than {min_years} reference values exist "
            f"(up to {thin} cell(s) in a month)",
            file=sys.stderr,
        )

    # Each value covers its window: from the first month's start to the next month's start.
    ends = pd.DatetimeIndex(out["time"].values)
    bounds = np.stack(
        [
            (ends - pd.DateOffset(months=window - 1)).values,
            (ends + pd.DateOffset(months=1)).values,
        ],
        axis=1,
    ).astype("datetime64[ns]")
    out = out.assign_coords(time_bounds=(("time", "nv"), bounds))
    out["time"].attrs.update(
        standard_name="time", long_name="first day of the window's last month", bounds="time_bounds"
    )
    out.attrs.update(
        standardized_index_method=method,
        standardized_index_window_months=window,
        standardized_index_reference=f"{ref_years[0]}-{ref_years[1]}",
    )
    print(
        f"standardized {', '.join(names)} ({distribution}): {window}-month window, reference "
        f"{ref_years[0]}-{ref_years[1]}, {out.sizes['time']} month(s)",
        file=sys.stderr,
    )
    return out


if __name__ == "__main__":
    standardized_index()
