# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "certifi",
#   "cftime",
#   "h5netcdf",
#   "h5py",
#   "numpy",
#   "pandas",
#   "scipy",
#   "xarray",
# ]
# ///
"""Fetch NOAA PSL (Hobbins) daily reference evapotranspiration for a date range as a weather-skills Zarr."""

from __future__ import annotations

import datetime as dt
import io
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

from weather_skills_core import DataError, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

BASE = "https://downloads.psl.noaa.gov/Projects/RefET/global"
_USER_AGENT = "weather-skills eto-fetch"
RETRY_SLEEPS_S = (10, 30)


class Product(NamedTuple):
    folder: str  # under BASE, holding one folder per year
    pattern: str  # file name; {ref} is ETos or ETrs, {ymd} the date
    first: dt.date
    references: tuple[str, ...]
    forcing: str
    grid: str


PRODUCTS = {
    "merra2": Product(
        "Gen-0/coarse_resolution/data_v2",
        "{ref}_{ymd}.nc",
        dt.date(1980, 1, 1),
        ("eto", "etr"),
        "MERRA-2",
        "0.5 x 0.625 degree, global",
    ),
    "merra2-fine": Product(
        "Gen-0/fine_resolution/data_v2",
        "{ref}_fine_{ymd}.nc",
        dt.date(1980, 1, 1),
        ("eto", "etr"),
        "MERRA-2, downscaled",
        "0.125 degree, land only",
    ),
    "ncep": Product(
        "NCEP",
        "{ref}_0.5_{ymd}.asc",
        dt.date(1979, 1, 1),
        ("etr",),
        "NCEP",
        "0.5 degree, land only",
    ),
}
# Output variable -> PSL file prefix and the reference crop.
VARIABLES = {
    "eto": ("ETos", "short reference crop (0.12 m grass), ASCE standardized Penman-Monteith"),
    "etr": ("ETrs", "tall reference crop (0.5 m alfalfa), ASCE standardized Penman-Monteith"),
}


def _ssl_context():
    import certifi

    return ssl.create_default_context(cafile=certifi.where())


def _get(url: str, *, missing_ok: bool = False) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    for attempt, pause in enumerate((*RETRY_SLEEPS_S, None)):
        try:
            with urllib.request.urlopen(req, timeout=120, context=_ssl_context()) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and missing_ok:
                return None
            if exc.code not in (429, 500, 502, 503, 504) or pause is None:
                raise DataError(f"{url}: HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            if pause is None:
                raise DataError(f"{url}: {getattr(exc, 'reason', exc)}") from None
        print(f"  retry {attempt + 1} for {url.rsplit('/', 1)[-1]} in {pause} s", file=sys.stderr)
        time.sleep(pause)
    raise AssertionError("unreachable")


def _url(product: str, var: str, day: dt.date) -> str:
    spec = PRODUCTS[product]
    name = spec.pattern.format(ref=VARIABLES[var][0], ymd=day.strftime("%Y%m%d"))
    return f"{BASE}/{spec.folder}/{day.year}/{name}"


def latest_day(product: str, var: str) -> dt.date | None:
    """Last day with a file for ``var``, from the newest year folder that has one."""
    spec = PRODUCTS[product]
    prefix = spec.pattern.format(ref=VARIABLES[var][0], ymd="")
    pattern = re.compile(re.escape(prefix.removesuffix(".nc").removesuffix(".asc")) + r"(\d{8})")
    year = dt.datetime.now(dt.UTC).year
    while year >= spec.first.year:
        listing = _get(f"{BASE}/{spec.folder}/{year}/", missing_ok=True)
        days = pattern.findall(listing.decode("utf-8", "replace")) if listing else []
        if days:
            stamp = max(days)
            return dt.date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:]))
        year -= 1
    return None


def _read_ascii(raw: bytes):
    """ESRI ASCII grid -> (values, lats ascending, lons)."""
    import numpy as np

    text = io.StringIO(raw.decode("ascii"))
    header = {}
    for _ in range(6):
        key, value = text.readline().split()
        header[key.lower()] = float(value)
    values = np.loadtxt(text, dtype="float32")
    values[values == header["nodata_value"]] = np.nan
    size = header["cellsize"]
    nrows, ncols = int(header["nrows"]), int(header["ncols"])
    lats = header["yllcorner"] + size * (np.arange(nrows) + 0.5)
    lons = header["xllcorner"] + size * (np.arange(ncols) + 0.5)
    return values[::-1], lats, lons  # rows run north to south


def read_grid(raw: bytes, var: str):
    """One PSL file's bytes -> (values, lats ascending, lons ascending), mm day-1."""
    import numpy as np
    import xarray as xr

    if raw[:4] == b"\x89HDF":
        engine = "h5netcdf"
    elif raw[:3] == b"CDF":
        engine = "scipy"
    else:
        return _read_ascii(raw)
    with xr.open_dataset(io.BytesIO(raw), engine=engine) as ds:
        da = ds[VARIABLES[var][0]]
        if "time" in da.dims:
            da = da.isel(time=0)
        da = da.sortby("lat").sortby("lon")
        values = da.values.astype("float32")
        values[np.abs(values) > 1e6] = np.nan  # fill values the file does not declare
        return values, da["lat"].values.astype("float64"), da["lon"].values.astype("float64")


def _subset(values, lats, lons, bbox):
    import numpy as np

    if bbox is None:
        return values, lats, lons
    north, west, south, east = bbox
    rows = np.nonzero((lats >= south) & (lats <= north))[0]
    if west <= east:
        cols = np.nonzero((lons >= west) & (lons <= east))[0]
        lon_out = lons[cols]
    else:  # crosses the antimeridian: west part, then the east part shifted by 360
        a = np.nonzero(lons >= west)[0]
        b = np.nonzero(lons <= east)[0]
        cols = np.concatenate([a, b])
        lon_out = np.concatenate([lons[a], lons[b] + 360.0])
    if rows.size == 0 or cols.size == 0:
        raise UsageError(f"--bbox {north}/{west}/{south}/{east} holds no grid cells.")
    return values[np.ix_(rows, cols)], lats[rows], lon_out


def _fetch_day(product, var, day, bbox):
    raw = _get(_url(product, var, day), missing_ok=True)
    if raw is None:
        return None
    try:
        grid = read_grid(raw, var)
    except Exception as exc:  # any decode failure is a data problem
        raise DataError(f"could not read {_url(product, var, day)}: {exc}") from exc
    return _subset(*grid, bbox)


@weather_skill(name="eto-fetch", version=_SKILL_VERSION)
@weather_skill.argument("--start-time", help="First day, YYYY-MM-DD (required unless probing).")
@weather_skill.argument("--end-time", help="Last day, YYYY-MM-DD (required unless probing).")
@weather_skill.argument("--bbox")
@weather_skill.argument(
    "--variable",
    "-v",
    action="append",
    choices=["eto", "etr"],
    help="eto (short grass reference, default) and/or etr (tall alfalfa reference).",
)
@weather_skill.argument(
    "--product",
    choices=["merra2", "merra2-fine", "ncep"],
    default="merra2",
    help="merra2 (0.5x0.625 deg, default), merra2-fine (0.125 deg land) or ncep (etr only).",
)
@weather_skill.argument(
    "--workers", type=int, default=6, help="Concurrent downloads. Default: 6."
)
@weather_skill.argument(
    "--probe-latest",
    nargs="?",
    const="",
    metavar="PRODUCT",
    probe=True,
    help="Print the last day with data for PRODUCT (default --product) and exit.",
)
def fetch(start_time, end_time, bbox, variable, product, workers, probe_latest, **kwargs):
    """Fetch NOAA PSL (Hobbins) daily reference evapotranspiration for a date range as a weather-skills Zarr."""
    import numpy as np
    import pandas as pd
    import xarray as xr

    variables = list(dict.fromkeys(variable)) if variable else None
    if probe_latest is not None:
        product = probe_latest or product
        if product not in PRODUCTS:
            raise UsageError(f"unknown product {product!r}; choose from: {', '.join(PRODUCTS)}")
        var = (variables or [PRODUCTS[product].references[0]])[0]
        latest = latest_day(product, var)
        print(latest.isoformat() if latest else "none")
        if latest:
            age = (dt.datetime.now(dt.UTC).date() - latest).days
            print(f"latest {product} {var} day {latest} is {age} days old.", file=sys.stderr)
        return None

    if start_time is None or end_time is None:
        raise UsageError("--start-time and --end-time are required unless --probe-latest is set.")
    if end_time < start_time:
        raise UsageError("--end-time is before --start-time.")
    if workers < 1:
        raise UsageError("--workers must be >= 1.")
    spec = PRODUCTS[product]
    variables = variables or [spec.references[0]]
    unsupported = [v for v in variables if v not in spec.references]
    if unsupported:
        raise UsageError(
            f"--product {product} has only {', '.join(spec.references)}; "
            f"{', '.join(unsupported)} needs --product merra2 or merra2-fine."
        )
    start = max(start_time, spec.first)
    if start > end_time:
        raise DataError(f"--product {product} starts on {spec.first}; the window ends before it.")
    days = [d.date() for d in pd.date_range(start, end_time, freq="D")]
    print(
        f"PSL reference ET ({product}): {', '.join(variables)}, {days[0]} to {days[-1]}, "
        f"{len(days) * len(variables)} file(s)",
        file=sys.stderr,
    )

    layers = {}
    for var in variables:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            grids = list(pool.map(lambda d, v=var: _fetch_day(product, v, d, bbox), days))
        have = [k for k, g in enumerate(grids) if g is not None]
        if not have:
            latest = latest_day(product, var)
            raise DataError(
                f"no {product} {var} files from {days[0]} to {days[-1]}; the last day with "
                f"data is {latest}. Check with --probe-latest."
            )
        # Days after the archive's last file are dropped; gaps inside it stay as NaN.
        if have[-1] < len(days) - 1:
            print(
                f"WARNING: no {var} files after {days[have[-1]]}; dropped "
                f"{len(days) - 1 - have[-1]} day(s) up to {days[-1]}.",
                file=sys.stderr,
            )
        var_days = days[: have[-1] + 1]
        missing = [var_days[k] for k, g in enumerate(grids[: len(var_days)]) if g is None]
        if missing:
            print(
                f"WARNING: {len(missing)} day(s) without a {var} file, written as NaN "
                f"(first {missing[0]}, last {missing[-1]}).",
                file=sys.stderr,
            )
        _, lats, lons = grids[have[0]]
        cube = np.full((len(var_days), lats.size, lons.size), np.nan, dtype="float32")
        for k in have:
            values, la, _ = grids[k]
            if values.shape != cube.shape[1:] or not np.allclose(la, lats):
                raise DataError(f"{product} {var} on {days[k]} is on a different grid.")
            cube[k] = values
        layers[var] = xr.DataArray(
            cube,
            dims=("time", "latitude", "longitude"),
            coords={
                "time": pd.DatetimeIndex(var_days).values.astype("datetime64[ns]"),
                "latitude": lats,
                "longitude": lons,
            },
            attrs={
                "units": "mm day-1",
                "long_name": f"reference evapotranspiration, {VARIABLES[var][1]}",
                "forcing": spec.forcing,
                "data_interval": "1 day",
            },
        )
    out = xr.Dataset(layers)  # variables ending on different days share one time axis
    times = out["time"].values
    out = out.assign_coords(
        time_bounds=(("time", "nv"), np.stack([times, times + np.timedelta64(1, "D")], axis=1))
    )
    out["time"].attrs.update(standard_name="time", axis="T", bounds="time_bounds")
    out["latitude"].attrs.update(standard_name="latitude", units="degrees_north", axis="Y")
    out["longitude"].attrs.update(standard_name="longitude", units="degrees_east", axis="X")
    out.attrs.update(
        weather_skills_source="psl-refet",
        title=f"NOAA PSL daily reference evapotranspiration ({product})",
        grid=spec.grid,
        source_url=f"{BASE}/{spec.folder}/",
        references=(
            "Hobbins, M. T. (2016), Trans. ASABE 59(2): 561-576, doi:10.13031/trans.59.10975; "
            "ASCE-EWRI (2005), The ASCE Standardized Reference Evapotranspiration Equation."
        ),
    )
    return out


if __name__ == "__main__":
    fetch()
