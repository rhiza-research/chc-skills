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
"""Rank each value of a weather-skills Zarr against the other values along a dimension."""

from __future__ import annotations

import sys

from weather_skills_core import Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"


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


def rank_values(values, ref_mask, ties="average"):
    """Rank along axis 0 of ``values`` among the entries marked by ``ref_mask``.

    An entry in the reference is ranked among the reference values; an entry outside it
    is ranked as if added to them. Rank 1 is the smallest. Returns ``(rank, count)``:
    ``count`` is how many values the rank is out of. NaN entries get NaN.
    """
    import numpy as np

    ref = values[ref_mask]
    n_ref = np.isfinite(ref).sum(axis=0)
    rank = np.full(values.shape, np.nan, dtype="float32")
    count = np.zeros(values.shape, dtype="int32")
    for k in range(values.shape[0]):
        x = values[k]
        less = np.sum(ref < x, axis=0)
        equal = np.sum(ref == x, axis=0)  # includes x itself when it is in the reference
        if not ref_mask[k]:
            equal = equal + 1
        if ties == "min":
            r = less + 1.0
        elif ties == "max":
            r = less + equal * 1.0
        else:
            r = less + (equal + 1) / 2.0
        r = np.where(np.isfinite(x), r, np.nan)
        rank[k] = r
        count[k] = np.where(np.isfinite(x), n_ref + (0 if ref_mask[k] else 1), 0)
    return rank, count


@weather_skill(name="rank", version=_SKILL_VERSION)
@weather_skill.argument("-i", "--input", type=Dataset("any"), required=True, help="Input Zarr.")
@weather_skill.argument("--dim", default="time", help="Dim to rank along. Default: time.")
@weather_skill.argument(
    "--variable", "-v", action="append", help="Variables to rank. Default: all with --dim."
)
@weather_skill.argument(
    "--reference",
    help="With --dim time: rank against these years only, YYYY-YYYY. Default: every entry.",
)
@weather_skill.argument(
    "--ties",
    choices=["average", "min", "max"],
    default="average",
    help="Rank given to equal values: average, min or max. Default: average.",
)
@weather_skill.argument(
    "--descending",
    action="store_true",
    help="Rank 1 is the largest value (wettest) instead of the smallest.",
)
@weather_skill.argument(
    "--min-count",
    type=int,
    default=10,
    help="Fewest values to rank among; fewer gives NaN. Default: 10.",
)
def rank(ds, output, dim, variable, reference, ties, descending, min_count, **kwargs):
    """Rank each value of a weather-skills Zarr against the other values along a dimension."""
    import numpy as np
    import pandas as pd
    import xarray as xr
    from weather_skills_core.units import dequantify_dataset

    if dim not in ds.dims:
        raise UsageError(f"--dim {dim!r} is not a dim of the input; dims: {list(ds.dims)}.")
    if min_count < 2:
        raise UsageError("--min-count must be >= 2.")
    names = [variable] if isinstance(variable, str) else variable
    with_dim = [v for v in ds.data_vars if dim in ds[v].dims]
    if not names:
        names = with_dim
    bad = [v for v in names if v not in with_dim]
    if bad or not names:
        raise UsageError(
            f"{bad or 'no variable'} has no {dim!r} dim; variables with it: {with_dim}."
        )

    ds = dequantify_dataset(ds[names])
    ref_mask = np.ones(ds.sizes[dim], bool)
    years = _parse_years(reference)
    if years:
        if dim != "time":
            raise UsageError("--reference needs --dim time.")
        y = pd.DatetimeIndex(ds["time"].values).year
        ref_mask = (y >= years[0]) & (y <= years[1])
        if not ref_mask.any():
            raise UsageError(f"--reference {reference} has no entries ({y.min()}-{y.max()} given).")

    out = xr.Dataset(coords=ds.coords, attrs=dict(ds.attrs))
    thin = 0
    for var in names:
        da = ds[var].transpose(dim, ...)
        values = da.values.astype("float64")
        if descending:
            values = -values
        r, n = rank_values(values, ref_mask, ties)
        few = (n < min_count) & np.isfinite(r)
        thin = max(thin, int(few.sum()))
        r[n < min_count] = np.nan
        order = "largest" if descending else "smallest"
        base = {"units": "1", "ranked_variable": var, "rank_dim": dim}
        out[f"{var}_rank"] = xr.DataArray(
            r,
            dims=da.dims,
            coords=da.coords,
            attrs={
                **base,
                "long_name": f"rank of {var} along {dim} (1 = {order})",
                "ties": ties,
                "rank_order": "descending" if descending else "ascending",
            },
        ).transpose(*ds[var].dims)
        out[f"{var}_rank_count"] = xr.DataArray(
            np.where(n >= min_count, n, 0).astype("int32"),
            dims=da.dims,
            coords=da.coords,
            attrs={**base, "long_name": f"number of {var} values ranked among"},
        ).transpose(*ds[var].dims)
    if years:
        out.attrs["rank_reference"] = f"{years[0]}-{years[1]}"
    if thin:
        print(
            f"  NaN where fewer than {min_count} values to rank among ({thin} value(s))",
            file=sys.stderr,
        )
    print(
        f"ranked {', '.join(names)} along {dim} ({ds.sizes[dim]} entries, "
        f"{int(ref_mask.sum())} in the reference, ties={ties}, "
        f"1 = {'largest' if descending else 'smallest'})",
        file=sys.stderr,
    )
    return out


if __name__ == "__main__":
    rank()
