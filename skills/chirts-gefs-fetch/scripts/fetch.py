# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "aiohttp",
#   "certifi",
#   "fsspec",
#   "h5py",
#   "numpy",
#   "xarray",
# ]
# ///
"""Fetch one CHC CHIRTS-GEFS maximum-temperature forecast for an issue date as a weather-skills Zarr."""

from __future__ import annotations

import datetime as dt
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from typing import NamedTuple

from weather_skills_core import DataError, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.1.0"

BASE = "https://data.chc.ucsb.edu/products/CHIRTS-GEFS/v1"
_USER_AGENT = "weather-skills/chirts-gefs-fetch"
_TIMEOUT = 120
_ATTEMPTS = 3
_RETRY_WAIT_S = 20

DAILY_LEADS = 16
# Means over the first N days from the issue date: product -> (folder, days).
RUNNING = {"5day": ("05_day", 5), "10day": ("10_day", 10), "15day": ("15_day", 15)}
PRODUCTS = ("daily", "5day", "10day", "15day", "pentad", "dekad")
PENTAD_LEADS = (0, 1, 2)
PENTAD_STARTS = (1, 6, 11, 16, 21, 26)
DEKAD_STARTS = (1, 11, 21)

# -v token -> (archive folder kind, NetCDF variable).
VARIABLES = {
    "tmax": ("data", "ctg_tmax"),
    "tmax_anomaly": ("anom", "ctg_tmax_anom"),
    "tmax_zscore": ("zscore", "ctg_tmax_zscore"),
}

# Global 0.05 deg grid, rows north to south: cell centres 69.975..-59.975 N, -179.975..179.975 E.
RES = 0.05
NORTH, WEST = 70.0, -180.0
NLAT, NLON = 2600, 7200
NO_DATA_YEAR = 2020  # GEFS v12 has no 2020 forecasts; CHC publishes nothing for it


class Window(NamedTuple):
    """One forecast window: its start offset from the issue date and its length in days."""

    step_days: int
    days: int


# --- calendar helpers ---------------------------------------------------------------------------


def _month_end(year: int, month: int) -> int:
    nxt = dt.date(year + month // 12, month % 12 + 1, 1)
    return (nxt - dt.timedelta(days=1)).day


def _period_days(year: int, month: int, index: int, starts: tuple[int, ...]) -> int:
    start = starts[index - 1]
    end = starts[index] if index < len(starts) else _month_end(year, month) + 1
    return end - start


def _period_of(day: dt.date, starts: tuple[int, ...]) -> int:
    """1-based pentad / dekad index of a period start date, or 0 when it is not one."""
    return starts.index(day.day) + 1 if day.day in starts else 0


def _shift_period(year: int, month: int, index: int, n: int, starts: tuple[int, ...]):
    k = (year * 12 + month - 1) * len(starts) + (index - 1) + n
    months, idx = divmod(k, len(starts))
    return months // 12, months % 12 + 1, idx + 1


# --- file plan ----------------------------------------------------------------------------------


def plan(product: str, init: dt.date, lead: int, var: str) -> tuple[Window | None, str]:
    """(window, relative path) of the one file that holds ``var`` for this request.

    ``daily`` holds 16 one-day leads, so its window is None.
    """
    kind = VARIABLES[var][0]
    if product == "daily":
        return None, f"daily_16day/global/{kind}/netcdf/{init:%Y/%m}/ctg_tmax_{init:%Y.%m.%d}.nc"
    if product in RUNNING:
        folder, days = RUNNING[product]
        rel = f"{folder}/global/{kind}/netcdf/{init:%Y/%m}/ctg_tmax_{init:%Y.%m.%d}.nc"
        return Window(0, days), rel
    starts = PENTAD_STARTS if product == "pentad" else DEKAD_STARTS
    year, month, idx = _shift_period(init.year, init.month, _period_of(init, starts), lead, starts)
    start = dt.date(year, month, starts[idx - 1])
    rel = (
        f"{product}_lead_{lead}/global/{kind}/netcdf/{year}/{month:02d}/"
        f"ctg_tmax_{year}.{month:02d}.{idx}.nc"
    )
    return Window((start - init).days, _period_days(year, month, idx, starts)), rel


def _check_request(product: str, init: dt.date, lead: int) -> None:
    if init.year == NO_DATA_YEAR:
        raise UsageError(
            "CHIRTS-GEFS has no 2020 forecasts (GEFS v12 skips 2020); pick another year."
        )
    if product == "pentad":
        if lead not in PENTAD_LEADS:
            raise UsageError("--lead for pentad must be 0, 1 or 2.")
        if init.day not in PENTAD_STARTS:
            raise UsageError(
                f"pentad forecasts are issued on days {', '.join(map(str, PENTAD_STARTS))} "
                f"of the month; got --date {init}."
            )
    elif product == "dekad":
        if lead != 0:
            raise UsageError("--lead for dekad must be 0 (CHC publishes lead 0 only).")
        if init.day not in DEKAD_STARTS:
            raise UsageError(
                f"dekad forecasts are issued on the 1st, 11th and 21st; got --date {init}."
            )
    elif lead != 0:
        raise UsageError("--lead applies to --product pentad and dekad only.")


# --- grid ---------------------------------------------------------------------------------------


class Box(NamedTuple):
    """Rows (north-to-south file index) and column segments of the requested cells."""

    rows: tuple[int, int]
    cols: list[tuple[int, int]]
    lats: object  # ndarray, north to south as in the file
    lons: object  # ndarray, increasing (shifted past 180 across the antimeridian)


def _overlap(centres, lo: float, hi: float):
    import numpy as np

    eps = 1e-6
    idx = np.nonzero((centres + RES / 2 > lo + eps) & (centres - RES / 2 < hi - eps))[0]
    return (int(idx[0]), int(idx[-1]) + 1) if idx.size else None


def box_for(bbox) -> Box:
    import numpy as np

    lats = np.round(NORTH - RES * (np.arange(NLAT) + 0.5), 4)
    lons = np.round(WEST + RES * (np.arange(NLON) + 0.5), 4)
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
            f"--bbox {north}/{west}/{south}/{east} holds no CHIRTS-GEFS cells "
            "(the grid covers 60S-70N)."
        )
    pieces = [lons[c0:c1] + (360.0 if k == 1 else 0.0) for k, (c0, c1) in enumerate(segs)]
    return Box(rows, segs, lats[rows[0] : rows[1]], np.concatenate(pieces))


# --- transport ----------------------------------------------------------------------------------


class _Missing(Exception):
    """The remote file does not exist."""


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


# --- reading ------------------------------------------------------------------------------------


def _read_file(rel: str, name: str, box: Box):
    """The box from one file: (values with a leading lead axis, init_date attr)."""
    import numpy as np

    with open_nc(rel) as h5:
        if name not in h5:
            raise DataError(f"{rel} has no variable {name!r} (found {', '.join(h5)})")
        y = np.asarray(h5["Y"][:])
        r0, r1 = box.rows
        if y.size != NLAT or abs(float(y[r0]) - float(box.lats[0])) > 1e-3:
            raise DataError(f"{rel} is not on the expected 0.05 deg CHIRTS-GEFS grid")
        var = h5[name]
        if var.ndim == 3:
            parts = [var[:, r0:r1, c0:c1] for c0, c1 in box.cols]
            values = np.concatenate(parts, axis=2)
        else:
            parts = [var[r0:r1, c0:c1] for c0, c1 in box.cols]
            values = np.concatenate(parts, axis=1)[None]
        init = h5.attrs.get("init_date", b"")
        init = init.decode() if isinstance(init, bytes) else str(init)
    values = values.astype("float32")
    values[~np.isfinite(values) | (values <= -9998.0)] = np.nan
    return values, init


def read(rel: str, name: str, box: Box):
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            out = _read_file(rel, name, box)
            print(f"  read {rel}", file=sys.stderr)
            return out
        except _Missing:
            raise DataError(
                f"CHIRTS-GEFS file not found: {rel}. Check the issue date with --probe-latest."
            ) from None
        except (DataError, UsageError):
            raise
        except Exception as exc:  # noqa: BLE001 - HTTP 429, dropped connection, file being rewritten
            if attempt == _ATTEMPTS:
                raise DataError(f"could not read {rel} after {_ATTEMPTS} attempts: {exc}") from None
            wait = _RETRY_WAIT_S * (3 if "429" in str(exc) else 1)
            print(f"  retrying {rel} in {wait}s: {exc}", file=sys.stderr)
            time.sleep(wait)
    raise AssertionError("unreachable")


# --- probe --------------------------------------------------------------------------------------

_DATE_FILE = re.compile(r"^ctg_tmax_(\d{4})\.(\d{2})\.(\d{2})\.nc$")
_PERIOD_FILE = re.compile(r"^ctg_tmax_(\d{4})\.(\d{2})\.(\d)\.nc$")


def _digits_desc(names: list[str]) -> list[str]:
    return sorted((n for n in names if n.isdigit()), reverse=True)


def find_latest(product: str, lead: int, kind: str) -> dt.date | None:
    """Latest issue date with a published file for one product (one lead for pentad)."""
    if product == "daily":
        folder = "daily_16day"
    elif product in RUNNING:
        folder = RUNNING[product][0]
    else:
        folder = f"{product}_lead_{lead}"
    base = f"{folder}/global/{kind}/netcdf"
    for year in _digits_desc(list_dir(base))[:2]:
        for month in _digits_desc(list_dir(f"{base}/{year}")):
            names = list_dir(f"{base}/{year}/{month}")
            if product in ("pentad", "dekad"):
                found = [tuple(map(int, m.groups())) for n in names if (m := _PERIOD_FILE.match(n))]
                if found:
                    starts = PENTAD_STARTS if product == "pentad" else DEKAD_STARTS
                    y, mo, idx = _shift_period(*max(found), -lead, starts)
                    return dt.date(y, mo, starts[idx - 1])
            else:
                found = [
                    dt.date(*map(int, m.groups())) for n in names if (m := _DATE_FILE.match(n))
                ]
                if found:
                    return max(found)
    return None


# --- dataset ------------------------------------------------------------------------------------

_ATTRS = {
    "tmax": {
        "standard_name": "air_temperature",
        "long_name": "Daily maximum 2 m air temperature",
        "units": "degree_Celsius",
    },
    "tmax_anomaly": {
        "long_name": "Daily maximum 2 m air temperature anomaly",
        "units": "delta_degC",
        "comment": "forecast minus the CHIRTS-GEFS climatology of the same window and season",
    },
    "tmax_zscore": {
        "long_name": "Standardized daily maximum 2 m air temperature anomaly",
        "units": "1",
        "comment": "anomaly divided by the CHIRTS-GEFS standard deviation of the same window",
    },
}


def build(product, init, lead, window, results, box):
    import numpy as np
    import xarray as xr
    from weather_skills_core.cf import stamp_cf_attrs
    from weather_skills_core.units import stamp_data_interval

    first = next(iter(results.values()))
    n = first.shape[0]
    if window is None:  # daily: one step per lead day
        steps, days = list(range(n)), 1
    else:
        steps, days = [window.step_days], window.days
    step_td = np.array([np.timedelta64(s, "D") for s in steps]).astype("timedelta64[ns]")
    data_vars = {v: (("step", "latitude", "longitude"), a) for v, a in results.items()}
    ds = xr.Dataset(
        data_vars, coords={"step": step_td, "latitude": box.lats, "longitude": box.lons}
    )
    ds = ds.sortby("latitude")
    init_time = np.datetime64(init.isoformat(), "ns")
    ds = ds.assign_coords(time=init_time)
    ds = ds.assign_coords(valid_time=("step", init_time + ds["step"].values))
    ds["time"].attrs.update(
        standard_name="forecast_reference_time", long_name="forecast issue date"
    )
    ds["step"].attrs.update(
        standard_name="forecast_period", long_name="start of the forecast window from issue date"
    )
    ds["valid_time"].attrs.update(standard_name="time", long_name="start of the forecast window")
    ds["latitude"].attrs.update(standard_name="latitude", units="degrees_north", axis="Y")
    ds["longitude"].attrs.update(standard_name="longitude", units="degrees_east", axis="X")
    for var in results:
        ds[var].attrs.update(_ATTRS[var])
        ds[var].attrs["cell_methods"] = (
            "time: maximum" if days == 1 else "time: maximum within days time: mean over days"
        )
    ds = stamp_data_interval(ds, period=f"{days} day")
    ds.attrs.update(
        Conventions="CF-1.13",
        title=f"CHIRTS-GEFS {product} maximum temperature forecast",
        source=(
            "CHC CHIRTS-GEFS v1: GEFS forecast anomalies rescaled onto the CHIRTS-ERA5 "
            "climatology, 0.05 deg"
        ),
        institution="Climate Hazards Center, University of California, Santa Barbara",
        references=BASE,
        weather_skills_source="chirts-gefs",
        product=product,
        initialization_date=init.isoformat(),
    )
    if product in ("pentad", "dekad"):
        ds.attrs["lead"] = lead
    stamp_cf_attrs(ds)
    return ds


def _variables(variable) -> list[str]:
    if isinstance(variable, str):
        variable = [variable]
    wanted = list(dict.fromkeys(variable)) if variable else ["tmax"]
    unknown = [v for v in wanted if v not in VARIABLES]
    if unknown:
        raise UsageError(f"unknown variable(s) {unknown}; choose from: {', '.join(VARIABLES)}")
    return wanted


@weather_skill(name="chirts-gefs-fetch", version=_SKILL_VERSION)
@weather_skill.argument("--date", help="Forecast issue date YYYY-MM-DD (required unless probing).")
@weather_skill.argument(
    "--product",
    choices=list(PRODUCTS),
    default="daily",
    help="daily (16 daily leads), 5day/10day/15day means from the issue date, "
    "pentad or dekad (CHC calendar periods). Default: daily.",
)
@weather_skill.argument(
    "--lead",
    type=int,
    default=0,
    help="Periods ahead for --product pentad (0, 1, 2); dekad has lead 0 only. Default: 0.",
)
@weather_skill.argument("--bbox")
@weather_skill.argument(
    "--variable",
    "-v",
    action="append",
    help="tmax (default), tmax_anomaly, tmax_zscore; repeat for several.",
)
@weather_skill.argument(
    "--probe-latest",
    nargs="?",
    const="",
    metavar="PRODUCT",
    probe=True,
    help="Print the latest issue date for PRODUCT (default --product) and exit.",
)
def fetch(date, product, lead, bbox, variable, probe_latest, **kwargs):
    """Fetch one CHC CHIRTS-GEFS maximum-temperature forecast for an issue date as a weather-skills Zarr."""
    if probe_latest is not None:
        product = probe_latest or product
        if product not in PRODUCTS:
            raise UsageError(f"unknown product {product!r}; choose from: {', '.join(PRODUCTS)}")
        if product == "pentad" and lead not in PENTAD_LEADS:
            raise UsageError("--lead for pentad must be 0, 1 or 2.")
        kind = VARIABLES[_variables(variable)[0]][0]
        latest = find_latest(product, lead if product == "pentad" else 0, kind)
        print(latest.isoformat() if latest else "none")
        if latest:
            age = (dt.datetime.now(dt.UTC).date() - latest).days
            print(f"latest {product} issue date {latest} is {age} days old.", file=sys.stderr)
        return None

    if date is None:
        raise UsageError("--date is required unless --probe-latest is set.")
    init: dt.date = date
    variables = _variables(variable)
    _check_request(product, init, lead)
    box = box_for(bbox)
    print(
        f"CHIRTS-GEFS {product} issued {init}: {len(box.lats)}x{len(box.lons)} cells, "
        f"{', '.join(variables)}",
        file=sys.stderr,
    )
    results = {}
    window = None
    for var in variables:
        window, rel = plan(product, init, lead, var)
        values, file_init = read(rel, VARIABLES[var][1], box)
        if product in ("daily", *RUNNING) and file_init and file_init != f"{init:%Y.%m.%d}":
            raise DataError(f"{rel} says init_date {file_init}, expected {init:%Y.%m.%d}")
        results[var] = values
    return build(product, init, lead, window, results, box)


if __name__ == "__main__":
    fetch()
