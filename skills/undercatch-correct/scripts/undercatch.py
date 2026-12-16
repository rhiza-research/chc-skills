# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.2",
#   "xarray",
#   "numpy",
#   "rasterio>=1.3",
# ]
# ///
"""Apply or remove the Legates-Willmott gauge undercatch correction on a precipitation Zarr."""

from __future__ import annotations

import os
import sys

import numpy as np
import rasterio
import xarray as xr
from weather_skills_core import Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

# Monthly 0.5° global factors (rows 90N→90S, cols 180W→180E), one GeoTIFF per month.
FACTORS_URL = (
    "https://data.chc.ucsb.edu/products/CHIRPS/v3.0/diagnostics/legates-willmott_corrections"
)
CELL = 0.5
MARK = "undercatch_correction"


def _read_month(month: int, source: str) -> np.ndarray:
    path = source.rstrip("/") + f"/legates_corrfactor_0.5Deg.90N90S.{month:02d}.tif"
    if not source.startswith(("http://", "https://")) and not os.path.isfile(path):
        raise UsageError(f"factor file not found: {path}")
    try:
        with rasterio.open(path) as src:
            grid = src.read(1).astype(np.float64)
    except rasterio.errors.RasterioIOError as err:
        raise RuntimeError(f"could not read {path}: {err}") from err
    if grid.shape != (360, 720):
        raise RuntimeError(f"{path}: expected a 360 x 720 0.5° grid, got {grid.shape}")
    return grid


@weather_skill(name="undercatch-correct", version=_SKILL_VERSION)
@weather_skill.argument(
    "-i", "--input", type=Dataset(["spatial", "point_obs"]), required=True, dest="ds"
)
@weather_skill.argument(
    "--variable", "-v", required=True, help="Precipitation variable to scale (e.g. precip)."
)
@weather_skill.argument(
    "--remove",
    action="store_true",
    help="Divide by the factors instead of multiplying (for CHIRPS3-trained forecasts).",
)
@weather_skill.argument(
    "--factors-dir",
    default=os.environ.get("UNDERCATCH_FACTORS_DIR", FACTORS_URL),
    help="Folder or URL holding legates_corrfactor_0.5Deg.90N90S.MM.tif. Default: CHC server.",
)
def undercatch(ds, variable, remove, factors_dir, **kwargs):
    """Apply or remove the Legates-Willmott gauge undercatch correction on a precipitation Zarr."""
    if variable not in ds.data_vars:
        raise UsageError(
            f"variable {variable!r} not in input; available: {', '.join(ds.data_vars)}"
        )
    if MARK in ds[variable].attrs:
        raise UsageError(
            f"{variable!r} already has {MARK} = {ds[variable].attrs[MARK]!r}; "
            "correct the uncorrected input instead"
        )
    lat_name = "latitude" if "latitude" in ds.coords else "lat"
    lon_name = "longitude" if "longitude" in ds.coords else "lon"
    if lat_name not in ds.coords or lon_name not in ds.coords:
        raise UsageError("input needs latitude and longitude coordinates")
    if "time" not in ds.coords:
        raise UsageError("input needs a time coordinate: the factors are monthly")

    lat, lon = ds[lat_name], ds[lon_name]
    if not (np.isfinite(lat).all() and np.isfinite(lon).all()):
        raise UsageError("input has missing latitude or longitude values")

    # The month comes from the valid date: init + lead for forecasts, time otherwise.
    # shortcut: a multi-day window takes the month of its time label, upgrade if windows
    # crossing month ends need day-weighted factors.
    valid = ds["time"] + ds["step"] if "step" in ds.coords else ds["time"]
    month = valid.dt.month

    # Nearest 0.5° factor cell for every grid cell or station.
    row = np.clip(np.floor((90.0 - lat) / CELL), 0, 359).astype(int)
    col = np.floor(((lon + 180.0) % 360.0) / CELL).astype(int)

    months = sorted({int(m) for m in np.unique(month.values)})
    stack = np.full((12, 360, 720), np.nan)
    for m in months:
        stack[m - 1] = _read_month(m, factors_dir)
    table = xr.DataArray(stack, dims=("_month", "_row", "_col"))
    factor = table.isel(_month=month - 1, _row=row, _col=col)

    out = ds.copy()
    attrs = ds[variable].attrs
    out[variable] = (ds[variable] / factor) if remove else (ds[variable] * factor)
    out[variable].attrs = {
        **attrs,
        MARK: (
            "Legates-Willmott factor divided out" if remove else "Legates-Willmott factor applied"
        ),
    }

    print(
        f"{'divided' if remove else 'multiplied'} {variable} by Legates-Willmott factors for "
        f"months {months}: factor {float(factor.min()):.3f}–{float(factor.max()):.3f}, "
        f"mean {float(factor.mean()):.3f}",
        file=sys.stderr,
    )
    return out


if __name__ == "__main__":
    undercatch()
