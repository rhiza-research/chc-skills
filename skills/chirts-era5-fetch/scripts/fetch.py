# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "aiohttp",
#   "certifi",
#   "fsspec",
#   "h5py",
#   "numpy",
#   "rasterio",
#   "xarray",
#   "zarr",
# ]
# ///
"""Fetch CHC CHIRTS-ERA5 daily, pentad or monthly temperature and heat data as a weather-skills Zarr."""

from __future__ import annotations

import datetime as dt
import re
import shutil
import ssl
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

from weather_skills_core import DataError, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.1.0"

BASE = "https://data.chc.ucsb.edu/experimental/CHIRTS-ERA5"
_USER_AGENT = "weather-skills/chirts-era5-fetch"
_TIMEOUT = 120
DEFAULT_WORKERS = 4
FIRST_YEAR = 1980

# Quasi-global 0.05 deg grid, cell centres -59.975..69.975 N and -179.975..179.975 E.
RES = 0.05
SOUTH, NORTH, WEST = -60.0, 70.0, -180.0
NLAT, NLON = 2600, 7200
NODATA_BELOW = -9998.0  # files mark missing (ocean) cells with -9999

PRODUCTS = ("daily", "pentad", "monthly")
PENTAD_STARTS = (1, 6, 11, 16, 21, 26)
# Refuse requests whose output would not fit comfortably in memory.
# Values per written block: about 2**25 (128 MB of float32), as chirps-fetch.
BLOCK_VALUES = 2**25
# NetCDF read attempts before falling back to the GeoTIFFs of the same data. CHC rewrites the
# current year's file in place, and a failed rewrite can leave it truncated for days.
_ATTEMPTS = 2
_RETRY_WAIT_S = 20


class Var(NamedTuple):
    """How one variable is stored in the archive."""

    folder: str  # top-level folder under BASE
    kind: str  # "nc" (Tmax, Tmin NetCDF) or "tif" (GeoTIFF only)
    stem: str  # NetCDF variable stem (Tmax) or GeoTIFF file prefix (HI.)


VARIABLES = {
    "tmax": Var("tmax", "nc", "Tmax"),
    "tmin": Var("tmin", "nc", "Tmin"),
    "heat_index": Var("hi", "tif", "HI."),
    "wbgt": Var("wbgt", "tif", "WBGT."),
    "vpd": Var("vpd", "tif", "CHIRTS-ERA5vpd."),
}


# --- calendar -----------------------------------------------------------------------------------


class Period(NamedTuple):
    """One output time step: its first and last day (inclusive)."""

    start: dt.date
    end: dt.date


def _month_end(year: int, month: int) -> dt.date:
    nxt = dt.date(year + month // 12, month % 12 + 1, 1)
    return nxt - dt.timedelta(days=1)


def _pentad_index(day: dt.date) -> int:
    """1-based CHC pentad (1-6) of a day; pentad 6 runs to the month end."""
    return min((day.day - 1) // 5 + 1, 6)


def period_of(product: str, day: dt.date) -> Period:
    """The product period that contains ``day``."""
    if product == "daily":
        return Period(day, day)
    if product == "monthly":
        return Period(day.replace(day=1), _month_end(day.year, day.month))
    idx = _pentad_index(day)
    start = day.replace(day=PENTAD_STARTS[idx - 1])
    end = _month_end(day.year, day.month) if idx == 6 else start + dt.timedelta(days=4)
    return Period(start, end)


def periods(product: str, windows: list[tuple[dt.date, dt.date]]) -> list[Period]:
    """Every period that overlaps any window, sorted and without repeats."""
    out: set[Period] = set()
    for start, end in windows:
        day = start
        while day <= end:
            p = period_of(product, day)
            out.add(p)
            day = p.end + dt.timedelta(days=1)
    return sorted(out)


def _stamp(product: str, start: dt.date) -> str:
    """Date part of a GeoTIFF name: 2025.12.31, 2025.12.6 (pentad) or 2025.12 (monthly)."""
    if product == "daily":
        return start.strftime("%Y.%m.%d")
    if product == "monthly":
        return start.strftime("%Y.%m")
    return f"{start:%Y.%m}.{_pentad_index(start)}"


# --- archive paths ------------------------------------------------------------------------------


def nc_path(var: str, product: str, year: int) -> str:
    v = VARIABLES[var]
    if product == "monthly":
        return f"{v.folder}/netcdf/monthly/CHIRTS-ERA5.monthly_{v.stem}.monthly.nc"
    if product == "pentad":
        return f"{v.folder}/netcdf/pentads/CHIRTS-ERA5.pentads_{v.stem}.{year}.pentads.nc"
    return f"{v.folder}/netcdf/daily/CHIRTS-ERA5.daily_{v.stem}.{year}.nc"


def tif_prefix(var: str, product: str) -> str:
    """GeoTIFF file prefix: CHIRTS-ERA5.daily_Tmax. for tmax / tmin, the stem for the others."""
    v = VARIABLES[var]
    if v.kind == "nc":
        folder = {"daily": "daily", "pentad": "pentads", "monthly": "monthly"}[product]
        return f"CHIRTS-ERA5.{folder}_{v.stem}."
    return v.stem


def tif_path(var: str, product: str, start: dt.date) -> str:
    v = VARIABLES[var]
    name = f"{tif_prefix(var, product)}{_stamp(product, start)}.tif"
    if product == "daily":
        return f"{v.folder}/tifs/daily/{start.year}/{name}"
    folder = "pentads" if product == "pentad" else "monthly"
    return f"{v.folder}/tifs/{folder}/{name}"


# --- grid ---------------------------------------------------------------------------------------


class Box(NamedTuple):
    """Rows (ascending-latitude index) and column segments of the requested cells."""

    rows: tuple[int, int]  # [r0, r1) on the south-to-north grid
    cols: list[tuple[int, int]]  # [c0, c1) segments, west to east (two across the antimeridian)
    lats: object  # ndarray of cell centres, ascending
    lons: object  # ndarray of cell centres, increasing (shifted past 180 across the antimeridian)


def _centres(origin: float, n: int):
    import numpy as np

    return np.round(origin + RES * (np.arange(n) + 0.5), 4)


def _overlap(centres, lo: float, hi: float):
    """[i0, i1) of cells that overlap (lo, hi), not only touch it."""
    import numpy as np

    eps = 1e-6
    idx = np.nonzero((centres + RES / 2 > lo + eps) & (centres - RES / 2 < hi - eps))[0]
    return (int(idx[0]), int(idx[-1]) + 1) if idx.size else None


def box_for(bbox) -> Box:
    import numpy as np

    lats, lons = _centres(SOUTH, NLAT), _centres(WEST, NLON)
    if bbox is None:
        return Box((0, NLAT), [(0, NLON)], lats, lons)
    north, west, south, east = bbox
    rows = _overlap(lats, south, north)
    if west <= east:
        segs = [_overlap(lons, west, east)]
    else:  # crosses the antimeridian: west part, then east part shifted past 180
        segs = [_overlap(lons, west, 180.0), _overlap(lons, -180.0, east)]
    segs = [s for s in segs if s is not None]
    if rows is None or not segs:
        raise UsageError(
            f"--bbox {north}/{west}/{south}/{east} holds no CHIRTS-ERA5 cells "
            "(the grid covers 60S-70N)."
        )
    pieces = [lons[c0:c1] + (360.0 if k == 1 else 0.0) for k, (c0, c1) in enumerate(segs)]
    lon_out = np.concatenate(pieces)
    return Box(rows, segs, lats[rows[0] : rows[1]], lon_out)


# --- transport ----------------------------------------------------------------------------------


def _ssl_context():
    import certifi

    # certifi: some OS trust stores hold an expired cross-signed root that fails this chain.
    return ssl.create_default_context(cafile=certifi.where())


def open_nc(rel: str):
    """Open a remote NetCDF4 (HDF5) file for range reads of the chunks a box needs."""
    import fsspec
    import h5py

    fs = fsspec.filesystem("https", ssl=_ssl_context(), headers={"User-Agent": _USER_AGENT})
    url = f"{BASE}/{rel}"
    try:
        handle = fs.open(url, block_size=8 * 2**20, cache_type="blockcache")
    except FileNotFoundError:
        # fsspec reports any failed HEAD (404, 429, 5xx) as FileNotFoundError.
        code = _http_status(url)
        if code == 404:
            raise _Missing(rel) from None
        raise OSError(f"HTTP {code} opening {rel}") from None
    return h5py.File(handle, "r")


def _http_status(url: str) -> int:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT, context=_ssl_context()) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except urllib.error.URLError:
        return 0


def tif_source(rel: str) -> str:
    """Something rasterio can open; tests point this at local files."""
    return f"/vsicurl/{BASE}/{rel}"


def list_dir(rel: str) -> list[str]:
    """Names in one archive folder (empty when it does not exist)."""
    req = urllib.request.Request(f"{BASE}/{rel}/", headers={"User-Agent": _USER_AGENT})
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(req, timeout=_TIMEOUT, context=_ssl_context()) as resp:
                html = resp.read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return []
            if exc.code != 429 or attempt == _ATTEMPTS:
                raise DataError(f"listing of {rel!r} failed: HTTP {exc.code}") from None
            print(f"  server busy (HTTP 429); retrying in {3 * _RETRY_WAIT_S}s", file=sys.stderr)
            time.sleep(3 * _RETRY_WAIT_S)
        except urllib.error.URLError as exc:
            raise DataError(f"listing of {rel!r} failed: {exc.reason}") from None
    return [h.rstrip("/") for h in re.findall(r'href="([^"?/][^"]*)"', html)]


class _Missing(Exception):
    """The remote file does not exist."""


class _Untrusted(Exception):
    """The file exists but its time axis cannot be trusted."""


# --- NetCDF reads (tmax, tmin) ------------------------------------------------------------------


def _nc_dates(h5) -> list[dt.date]:
    """Decode the file's time axis (``days since 1980-1-1``) to dates."""
    units = h5["time"].attrs.get("units", b"days since 1980-1-1")
    units = units.decode() if isinstance(units, bytes) else str(units)
    m = re.match(r"days since (\d{4})-(\d{1,2})-(\d{1,2})", units)
    if not m:
        raise DataError(f"unexpected time units {units!r} in CHIRTS-ERA5 file")
    origin = dt.date(*map(int, m.groups()))
    return [origin + dt.timedelta(days=round(float(t))) for t in h5["time"][:]]


def _runs(indices: list[int]) -> list[tuple[int, int]]:
    """Group sorted indices into [start, stop) runs so each run is one slice read."""
    out: list[tuple[int, int]] = []
    for i in indices:
        if out and out[-1][1] == i:
            out[-1] = (out[-1][0], i + 1)
        else:
            out.append((i, i + 1))
    return out


def _read_nc_file(rel: str, wanted: list[Period], box: Box):
    """Read the box for the wanted periods from one file.

    Returns ({period start: 2-D array}, wanted periods the file's time axis lacks).
    """
    import numpy as np

    with open_nc(rel) as h5:
        lat = np.asarray(h5["latitude"][:])
        r0, r1 = box.rows
        # The NetCDF stores latitude south to north on the same cell centres as the grid.
        if lat.size != NLAT or abs(float(lat[r0]) - float(box.lats[0])) > 1e-3:
            raise DataError(f"{rel} is not on the expected 0.05 deg CHIRTS-ERA5 grid")
        dates = _nc_dates(h5)
        if "pentads" in rel and len(dates) != 72:
            # A part-year pentad file can skip pentads and label the rest in sequence, so its
            # labels drift (2026: two pentads early by September). Only whole years are trusted.
            raise _Untrusted(f"{len(dates)} of 72 pentads")
        index = {d: i for i, d in enumerate(dates)}
        hits = sorted(index[p.start] for p in wanted if p.start in index)
        temp = h5["temp"]
        out = {}
        for t0, t1 in _runs(hits):
            parts = [temp[t0:t1, r0:r1, c0:c1] for c0, c1 in box.cols]
            block = np.concatenate(parts, axis=2).astype("float32")
            block[block <= NODATA_BELOW] = np.nan
            for k in range(t1 - t0):
                out[dates[t0 + k]] = block[k]
    return out, [p for p in wanted if p.start not in index]


def read_nc_var(var: str, product: str, wanted: list[Period], box: Box):
    """Read one NetCDF variable, one file per year (one for monthly).

    Returns ({period start: 2-D array}, periods of files that could not be read).
    """
    by_file: dict[str, list[Period]] = {}
    for p in wanted:
        by_file.setdefault(nc_path(var, product, p.start.year), []).append(p)
    out: dict = {}
    unreadable: list[Period] = []
    for rel, ps in by_file.items():
        busy = False  # refused with HTTP 429 on any attempt
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                got, absent = _read_nc_file(rel, ps, box)
                out.update(got)
                # The pentad and monthly NetCDFs can trail the GeoTIFFs by weeks.
                unreadable.extend(absent)
                print(f"  read {rel}", file=sys.stderr)
                break
            except _Missing:
                print(f"  missing {rel}; trying its GeoTIFFs", file=sys.stderr)
                unreadable.extend(ps)
                break
            except _Untrusted as why:
                print(f"  {rel} holds {why}; reading its GeoTIFFs instead", file=sys.stderr)
                unreadable.extend(ps)
                break
            except (DataError, UsageError):
                raise
            except Exception as exc:  # noqa: BLE001 - truncated HDF5, HTTP 429, dropped connection
                why = str(exc) or type(exc).__name__
                busy = busy or "429" in why
                # The GeoTIFFs are for broken files: when the server is refusing requests,
                # reading them instead would cost far more requests, so stop.
                if attempt == _ATTEMPTS and not busy:
                    print(f"  cannot read {rel} ({why}); using its GeoTIFFs", file=sys.stderr)
                    unreadable.extend(ps)
                    break
                if attempt == _ATTEMPTS:
                    raise DataError(
                        f"data.chc.ucsb.edu refused more requests (HTTP 429) reading {rel}; "
                        "wait a few minutes and run again with fewer --workers."
                    ) from None
                wait = _RETRY_WAIT_S * (3 if busy else 1)
                print(f"  retrying {rel} in {wait}s: {why}", file=sys.stderr)
                time.sleep(wait)
    return out, unreadable


# --- GeoTIFF reads (heat_index, wbgt, vpd) ------------------------------------------------------


def _gdal_env() -> dict:
    import certifi

    return {
        "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
        "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif",
        "GDAL_HTTP_MAX_RETRY": "3",
        "GDAL_HTTP_RETRY_DELAY": "5",
        "GDAL_HTTP_USERAGENT": _USER_AGENT,
        "GDAL_CURL_CA_BUNDLE": certifi.where(),
    }


def read_tif(rel: str, box: Box):
    """Read the box from one GeoTIFF (north-up, one-row strips), or None when it is missing."""
    import numpy as np
    import rasterio
    from rasterio.errors import RasterioIOError
    from rasterio.windows import Window

    try:
        with rasterio.Env(**_gdal_env()), rasterio.open(tif_source(rel)) as src:
            if src.width != NLON or src.height != NLAT:
                raise DataError(f"{rel} is {src.width}x{src.height}, not the {NLON}x{NLAT} grid")
            # Rows in the file run north to south; whole rows cost no more than a window.
            r0, r1 = box.rows
            top = NLAT - r1
            rows = src.read(1, window=Window(0, top, NLON, r1 - r0))
    except RasterioIOError as exc:
        msg = str(exc)
        if "404" in msg or "No such file" in msg or "does not exist" in msg:
            return None
        raise DataError(f"could not read {rel}: {exc}") from exc
    block = np.concatenate([rows[:, c0:c1] for c0, c1 in box.cols], axis=1)[::-1]
    block = block.astype("float32")
    block[block <= NODATA_BELOW] = np.nan
    return block


def read_tif_var(var: str, product: str, wanted: list[Period], box: Box, workers: int) -> dict:
    paths = [tif_path(var, product, p.start) for p in wanted]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        blocks = list(pool.map(lambda rel: read_tif(rel, box), paths))
    out = {}
    for p, rel, block in zip(wanted, paths, blocks, strict=True):
        if block is None:
            print(f"  missing {rel}", file=sys.stderr)
        else:
            out[p.start] = block
    print(f"  read {len(out)} of {len(paths)} {var} file(s)", file=sys.stderr)
    return out


# --- probe --------------------------------------------------------------------------------------

# A land cell in the Congo basin with data on every day: lat -1.025, lon 20.025.
_PROBE_ROW, _PROBE_COL = 1179, 4000


def _probe_nc(var: str, product: str) -> Period | None:
    import numpy as np

    this_year = dt.datetime.now(dt.UTC).year
    years = [this_year] if product == "monthly" else [this_year, this_year - 1]
    for year in years:
        rel = nc_path(var, product, year)
        try:
            h5 = open_nc(rel)
        except (_Missing, FileNotFoundError):
            continue
        with h5:
            dates = _nc_dates(h5)
            temp = h5["temp"]
            step = (temp.chunks or (32,))[0]
            # The current year's daily file holds every day of the year; days not yet
            # processed are -9999. Walk back one time chunk at a time to the last valid value.
            stop = len(dates)
            while stop > 0:
                start = max(0, stop - step)
                col = np.asarray(temp[start:stop, _PROBE_ROW, _PROBE_COL])
                valid = np.nonzero(col > NODATA_BELOW)[0]
                if valid.size:
                    return period_of(product, dates[start + int(valid[-1])])
                stop = start
    return None


_TIF_DATE = {
    "daily": re.compile(r"(\d{4})\.(\d{2})\.(\d{2})\.tif$"),
    "pentad": re.compile(r"(\d{4})\.(\d{2})\.([1-6])\.tif$"),
    "monthly": re.compile(r"(\d{4})\.(\d{2})\.tif$"),
}


def _probe_tif(var: str, product: str) -> Period | None:
    v = VARIABLES[var]
    rx = _TIF_DATE[product]
    if product == "daily":
        years = sorted((n for n in list_dir(f"{v.folder}/tifs/daily") if n.isdigit()), reverse=True)
        folders = [f"{v.folder}/tifs/daily/{y}" for y in years[:2]]
    else:
        folders = [f"{v.folder}/tifs/{'pentads' if product == 'pentad' else 'monthly'}"]
    for folder in folders:
        found = []
        for name in list_dir(folder):
            if name.startswith(tif_prefix(var, product)) and (m := rx.search(name)):
                y, mo, last = map(int, m.groups())
                if product == "daily":
                    found.append(dt.date(y, mo, last))
                elif product == "pentad":
                    found.append(dt.date(y, mo, PENTAD_STARTS[last - 1]))
                else:
                    found.append(dt.date(y, mo, 1))
        if found:
            return period_of(product, max(found))
    return None


def find_latest(var: str, product: str) -> Period | None:
    if VARIABLES[var].kind == "tif" or product == "pentad":
        # Part-year pentad NetCDFs carry drifting labels, so pentads are probed from GeoTIFFs.
        return _probe_tif(var, product)
    # Tmax / Tmin: the NetCDF or the GeoTIFFs can be ahead, so take the later of the two.
    found = [p for p in (_probe_nc(var, product), _probe_tif(var, product)) if p is not None]
    return max(found) if found else None


# --- dataset ------------------------------------------------------------------------------------

_ATTRS = {
    "tmax": {
        "standard_name": "air_temperature",
        "long_name": "Daily maximum 2 m air temperature",
        "units": "degree_Celsius",
    },
    "tmin": {
        "standard_name": "air_temperature",
        "long_name": "Daily minimum 2 m air temperature",
        "units": "degree_Celsius",
    },
    "heat_index": {
        "long_name": "Heat index at the hour of daily maximum temperature",
        "units": "degree_Celsius",
    },
    "wbgt": {
        "long_name": "Wet-bulb globe temperature at the hour of daily maximum temperature",
        "units": "degree_Celsius",
        "comment": "derived from the heat index: WBGT = -0.0034 HI^2 + 0.96 HI - 34 (HI in F)",
    },
    "vpd": {
        "standard_name": "water_vapor_saturation_deficit_in_air",
        "long_name": "Daily vapour pressure deficit",
        "units": "kPa",
    },
}
_DAILY_METHOD = {"tmax": "time: maximum", "tmin": "time: minimum", "vpd": "time: mean"}


def _cell_methods(var: str, product: str) -> str | None:
    """CF cell_methods; heat index and WBGT are values at one hour, so daily ones get none."""
    daily = _DAILY_METHOD.get(var)
    if product == "daily":
        return daily
    if var in ("tmax", "tmin"):
        return f"{daily} within days time: mean over days"
    return "time: mean"


def build(product: str, block: list[Period], results: dict, box: Box):
    """One block of periods as a Dataset on (time, latitude, longitude)."""
    import numpy as np
    import xarray as xr
    from weather_skills_core.cf import stamp_cf_attrs
    from weather_skills_core.decorator import prepare_dataset_output
    from weather_skills_core.units import stamp_data_interval

    shape = (len(box.lats), len(box.lons))
    data_vars = {}
    for var, values in results.items():
        stack = np.full((len(block), *shape), np.nan, dtype="float32")
        for k, p in enumerate(block):
            if p.start in values:
                stack[k] = values[p.start]
        data_vars[var] = (("time", "latitude", "longitude"), stack)

    times = np.array([np.datetime64(p.start.isoformat(), "ns") for p in block])
    ds = xr.Dataset(data_vars, coords={"time": times, "latitude": box.lats, "longitude": box.lons})
    ds["time"].attrs.update(standard_name="time", long_name="start of the period")
    ds["latitude"].attrs.update(standard_name="latitude", units="degrees_north", axis="Y")
    ds["longitude"].attrs.update(standard_name="longitude", units="degrees_east", axis="X")
    for var in results:
        ds[var].attrs.update(_ATTRS[var])
        if method := _cell_methods(var, product):
            ds[var].attrs["cell_methods"] = method

    if product == "daily":
        ds = stamp_data_interval(ds, period="1 day")
    elif product == "monthly":
        ds = stamp_data_interval(ds, period="1 month")
    else:
        # Pentad 6 runs to the month end, so pentads are uneven: write CF bounds.
        bounds = np.array(
            [
                [
                    np.datetime64(p.start.isoformat(), "ns"),
                    np.datetime64((p.end + dt.timedelta(days=1)).isoformat(), "ns"),
                ]
                for p in block
            ]
        )
        ds = ds.assign_coords(time_bounds=(("time", "nv"), bounds))
        ds["time"].attrs["bounds"] = "time_bounds"

    ds.attrs.update(
        Conventions="CF-1.13",
        title=f"CHIRTS-ERA5 {product} temperature and heat",
        source=(
            "CHC CHIRTS-ERA5: ERA5T temperature bias-corrected to the CHIRTS monthly "
            "climatology (1983-2016), 0.05 deg"
        ),
        institution="Climate Hazards Center, University of California, Santa Barbara",
        references="https://doi.org/10.15780/G2F08J",
        license="CC-BY-4.0",
        weather_skills_source="chirts-era5",
        product=product,
    )
    stamp_cf_attrs(ds)
    return prepare_dataset_output(ds)


def _has_data(results: dict, block: list[Period]) -> list[bool]:
    import numpy as np

    return [
        any(p.start in v and bool(np.isfinite(v[p.start]).any()) for v in results.values())
        for p in block
    ]


def _read_block(variables, product, block, box, workers) -> dict:
    results = {}
    for var in variables:
        if VARIABLES[var].kind == "nc":
            values, unreadable = read_nc_var(var, product, block, box)
            if unreadable:
                values.update(read_tif_var(var, product, unreadable, box, workers))
        else:
            values = read_tif_var(var, product, block, box, workers)
        results[var] = values
    return results


# --- skill --------------------------------------------------------------------------------------


def _variables(variable) -> list[str]:
    if isinstance(variable, str):
        variable = [variable]
    wanted = list(dict.fromkeys(variable)) if variable else ["tmax"]
    unknown = [v for v in wanted if v not in VARIABLES]
    if unknown:
        raise UsageError(f"unknown variable(s) {unknown}; choose from: {', '.join(VARIABLES)}")
    return wanted


def _windows(start_time, end_time) -> list[tuple[dt.date, dt.date]]:
    starts = start_time if isinstance(start_time, list) else [start_time]
    ends = end_time if isinstance(end_time, list) else [end_time]
    if not starts or starts[0] is None or not ends or ends[0] is None:
        raise UsageError("--start-time and --end-time are required unless --probe-latest is set.")
    windows = list(zip(starts, ends, strict=True))
    today = dt.datetime.now(dt.UTC).date()
    for s, _e in windows:
        if s.year < FIRST_YEAR:
            raise UsageError(f"CHIRTS-ERA5 starts {FIRST_YEAR}-01-01; got --start-time {s}.")
        if s > today:
            raise UsageError(f"--start-time {s} is in the future.")
    return [(s, min(e, today)) for s, e in windows]


@weather_skill(name="chirts-era5-fetch", version=_SKILL_VERSION)
@weather_skill.argument(
    "--start-time", action="append", help="First day YYYY-MM-DD; repeat with --end-time."
)
@weather_skill.argument(
    "--end-time", action="append", help="Last day YYYY-MM-DD; pairs with --start-time."
)
@weather_skill.argument("--bbox")
@weather_skill.argument(
    "--variable",
    "-v",
    action="append",
    help="tmax (default), tmin, heat_index, wbgt, vpd; repeat for several.",
)
@weather_skill.argument(
    "--product",
    choices=list(PRODUCTS),
    default="daily",
    help="daily, pentad (CHC pentads) or monthly. Default: daily.",
)
@weather_skill.argument(
    "--workers", type=int, default=DEFAULT_WORKERS, help="Concurrent GeoTIFF reads. Default: 4."
)
@weather_skill.argument(
    "--probe-latest",
    nargs="?",
    const="",
    metavar="VARIABLE",
    probe=True,
    help="Print the last day of the latest period with data for VARIABLE (default tmax).",
)
def fetch(start_time, end_time, bbox, variable, product, workers, probe_latest, **kwargs):
    """Fetch CHC CHIRTS-ERA5 daily, pentad or monthly temperature and heat data as a weather-skills Zarr."""
    if probe_latest is not None:
        var = probe_latest or (_variables(variable)[0])
        if var not in VARIABLES:
            raise UsageError(f"unknown variable {var!r}; choose from: {', '.join(VARIABLES)}")
        latest = find_latest(var, product)
        print(latest.end.isoformat() if latest else "none")
        if latest:
            age = (dt.datetime.now(dt.UTC).date() - latest.end).days
            print(f"latest {product} {var} ends {latest.end} ({age} days ago).", file=sys.stderr)
        return None

    if workers < 1:
        raise UsageError("--workers must be >= 1.")
    variables = _variables(variable)
    windows = _windows(start_time, end_time)
    box = box_for(bbox)
    wanted = periods(product, windows)
    out = kwargs["output"]
    per_step = len(box.lats) * len(box.lons) * len(variables)
    size = max(1, min(len(wanted), BLOCK_VALUES // per_step))
    print(
        f"CHIRTS-ERA5 {product}: {len(wanted)} step(s) {wanted[0].start}..{wanted[-1].end}, "
        f"{len(box.lats)}x{len(box.lons)} cells, {', '.join(variables)}; "
        f"writing {size} step(s) at a time",
        file=sys.stderr,
    )

    # Read and write a block of periods at a time. Steps without data in any variable are
    # held back until a later step has data, so the empty tail of the current year's files
    # (preallocated to 31 Dec) is never written.
    written, held, missing = 0, [], {v: [] for v in variables}
    try:
        for i in range(0, len(wanted), size):
            block = wanted[i : i + size]
            results = _read_block(variables, product, block, box, workers)
            for var, values in results.items():
                missing[var] += [p.start for p in block if p.start not in values]
            has = _has_data(results, block)
            if not any(has):
                held += block
                continue
            last = max(k for k, h in enumerate(has) if h)
            keep = held + block[: last + 1]
            ds = build(product, keep, results, box)
            if written == 0:
                ds.to_zarr(out, mode="w", consolidated=False)
            else:
                ds.to_zarr(out, mode="a", append_dim="time", consolidated=False)
            written += len(keep)
            held = block[last + 1 :]
        if written == 0:
            raise DataError(
                "no CHIRTS-ERA5 values in the requested box and dates. The data cover land "
                "only (no ocean), 1980 to about a week ago; check the dates with --probe-latest."
            )
        if held:
            print(
                f"  data end at {wanted[written - 1].end}; dropped {len(held)} later step(s)",
                file=sys.stderr,
            )
        _stamp_missing(out, missing, wanted[written - 1].start)
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise
    return out


def _stamp_missing(out, missing: dict, kept_end: dt.date) -> None:
    """Record source files absent from the archive, up to the last written step."""
    import zarr

    gaps = {v: [d.isoformat() for d in days if d <= kept_end] for v, days in missing.items()}
    gaps = {v: d for v, d in gaps.items() if d}
    if gaps:
        zarr.open_group(str(out), mode="a").attrs["missing_source_files"] = "; ".join(
            f"{v}: {', '.join(d)}" for v, d in gaps.items()
        )


if __name__ == "__main__":
    fetch()
