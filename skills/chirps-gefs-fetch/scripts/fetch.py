# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "certifi",
#   "numpy",
#   "rasterio",
#   "xarray",
# ]
# ///
"""Fetch one CHC CHIRPS-GEFS precipitation forecast for an issue date as a weather-skills Zarr."""

from __future__ import annotations

import datetime as dt
import ftplib
import re
import ssl
import sys
import tempfile
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

from weather_skills_core import DataError, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.1.0"

# The same tree is served over FTP (from the FTP root) and HTTPS (under data.chc.ucsb.edu).
FTP_HOST = "ftp.chc.ucsb.edu"
FTP_ROOT = "/products/CHIRPS-GEFS/v3"
HTTPS_BASE = "https://data.chc.ucsb.edu/products/CHIRPS-GEFS/v3"
PROTOCOLS = ("ftp", "https")
_USER_AGENT = "weather-skills/chirps-gefs-fetch"
_TIMEOUT = 120
DEFAULT_WORKERS = 4

DAILY_LEADS = 16
# Running totals from the issue date: product -> (folder, window days).
RUNNING = {"5day": ("05_day", 5), "10day": ("10_day", 10), "15day": ("15_day", 15)}
PRODUCTS = ("daily", "5day", "10day", "15day", "16day", "pentad", "dekad")
# Products whose folders hold anomalies next to the totals.
WITH_ANOMALY = {"5day", "10day", "15day", "pentad", "dekad"}
PENTAD_LEADS = (0, 1, 2)
PENTAD_STARTS = (1, 6, 11, 16, 21, 26)
DEKAD_STARTS = (1, 11, 21)

VARIABLES = ("precip", "precip_anomaly")
# Africa files are an exact subset of the global grid (same 0.05 deg cells and values).
AFRICA_BOX = (40.0, -20.0, -40.0, 55.0)  # N, W, S, E
# Products and kinds with an africa/ folder (dekad has africa totals only).
AFRICA_PATHS = {("5day", "data"), ("5day", "anom"), ("10day", "data"), ("10day", "anom")}
AFRICA_PATHS |= {("15day", "data"), ("15day", "anom"), ("dekad", "data")}
NODATA_BELOW = -9998.0  # files mark missing cells with -9999 and set no nodata tag
NO_DATA_YEAR = 2020  # GEFS v12 has no 2020 reforecast or forecast; CHC publishes nothing
FIRST_DATE = dt.date(2001, 1, 1)


class Window(NamedTuple):
    """One forecast window: its start offset from the issue date and its length in days."""

    step_days: int
    days: int


# --- calendar helpers -------------------------------------------------------------------------


def _month_end(year: int, month: int) -> int:
    nxt = dt.date(year + month // 12, month % 12 + 1, 1)
    return (nxt - dt.timedelta(days=1)).day


def _period_start(year: int, month: int, index: int, starts: tuple[int, ...]) -> dt.date:
    return dt.date(year, month, starts[index - 1])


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


# --- file plan --------------------------------------------------------------------------------


def _name(kind: str, stamp: str) -> str:
    return f"c3g_anom_{stamp}.tif" if kind == "anom" else f"c3g_{stamp}.tif"


def _ymd(day: dt.date) -> str:
    return day.strftime("%Y.%m.%d")


def _candidates(product: str, kind: str, region: str, build) -> list[str]:
    """Relative paths to try in order: the africa subset first when it serves the request."""
    paths = []
    if region == "africa" and (product, kind) in AFRICA_PATHS:
        paths.append(build("africa"))
    paths.append(build("global"))
    return paths


def plan(product: str, init: dt.date, lead: int, kind: str, region: str):
    """List the (window, candidate paths) for one variable kind (``data`` or ``anom``)."""
    if product == "daily":
        out = []
        for k in range(DAILY_LEADS):
            valid = init + dt.timedelta(days=k)
            path = f"daily/global/{init:%Y/%m/%d}/{_name(kind, _ymd(valid))}"
            out.append((Window(k, 1), [path]))
        return out
    if product in RUNNING:
        folder, days = RUNNING[product]
        paths = _candidates(
            product,
            kind,
            region,
            lambda reg: f"{folder}/{reg}/{kind}/{init.year}/{_name(kind, _ymd(init))}",
        )
        return [(Window(0, days), paths)]
    if product == "16day":
        return [(Window(0, 16), [f"16_day/{init:%Y/%m}/{_name(kind, _ymd(init))}"])]

    starts = PENTAD_STARTS if product == "pentad" else DEKAD_STARTS
    year, month, idx = _shift_period(init.year, init.month, _period_of(init, starts), lead, starts)
    start = _period_start(year, month, idx, starts)
    stamp = f"{year}.{month:02d}.{idx}"
    folder = f"{product}_lead_{lead}"
    paths = _candidates(
        product, kind, region, lambda reg: f"{folder}/{reg}/{kind}/{_name(kind, stamp)}"
    )
    window = Window((start - init).days, _period_days(year, month, idx, starts))
    return [(window, paths)]


def _check_request(product: str, init: dt.date, lead: int, variables: list[str]) -> None:
    if init.year == NO_DATA_YEAR:
        raise UsageError(
            "CHIRPS-GEFS has no 2020 forecasts (GEFS v12 skips 2020); pick another year."
        )
    if init < FIRST_DATE:
        raise UsageError(f"CHIRPS-GEFS starts {FIRST_DATE}; got --date {init}.")
    if "precip_anomaly" in variables and product not in WITH_ANOMALY:
        raise UsageError(
            f"--product {product} has no anomalies; precip_anomaly is published for "
            f"{', '.join(sorted(WITH_ANOMALY))}."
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


def _region_for(bbox) -> str:
    if bbox is None:
        return "global"
    north, west, south, east = bbox
    an, aw, as_, ae = AFRICA_BOX
    inside = west <= east and west >= aw and east <= ae and south >= as_ and north <= an
    return "africa" if inside else "global"


# --- transport --------------------------------------------------------------------------------


class _Missing(Exception):
    """The remote file or folder does not exist."""


def _ftp() -> ftplib.FTP:
    conn = ftplib.FTP(FTP_HOST, timeout=_TIMEOUT)
    conn.login()
    return conn


def _list_ftp(rel: str) -> list[str]:
    try:
        with _ftp() as conn:
            names = conn.nlst(f"{FTP_ROOT}/{rel}".rstrip("/"))
    except ftplib.error_perm:
        return []
    except (OSError, ftplib.Error) as exc:
        raise DataError(f"FTP listing of {rel!r} on {FTP_HOST} failed: {exc}") from None
    return [n.rstrip("/").rsplit("/", 1)[-1] for n in names]


_HREF = re.compile(r'href="([^"?/][^"]*)"')


def _list_https(rel: str) -> list[str]:
    import certifi

    req = urllib.request.Request(f"{HTTPS_BASE}/{rel}/", headers={"User-Agent": _USER_AGENT})
    # certifi: some OS trust stores hold an expired cross-signed root that fails this chain.
    ctx = ssl.create_default_context(cafile=certifi.where())
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT, context=ctx) as resp:
            html = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return []
        raise DataError(f"HTTPS listing of {rel!r} failed: HTTP {exc.code}") from None
    except urllib.error.URLError as exc:
        raise DataError(f"HTTPS listing of {rel!r} failed: {exc.reason}") from None
    return [h.rstrip("/") for h in _HREF.findall(html) if not h.startswith("..")]


def list_dir(rel: str, protocol: str) -> list[str]:
    """Names in one archive folder (empty when it does not exist)."""
    return _list_ftp(rel) if protocol == "ftp" else _list_https(rel)


def _download_ftp(rel: str, dest: Path) -> Path:
    last: Exception | None = None
    for _attempt in range(3):
        try:
            with _ftp() as conn, open(dest, "wb") as fh:
                conn.retrbinary(f"RETR {FTP_ROOT}/{rel}", fh.write, blocksize=1 << 20)
            return dest
        except ftplib.error_perm as exc:
            if str(exc).startswith("550"):
                raise _Missing(rel) from None
            raise DataError(f"FTP download of {rel} failed: {exc}") from None
        except (OSError, EOFError, ftplib.Error) as exc:  # TimeoutError is an OSError
            last = exc
    raise DataError(f"FTP download of {rel} failed after 3 attempts: {last}")


def open_source(rel: str, protocol: str, tmp: Path) -> str:
    """Return something rasterio can open: a downloaded file (ftp) or a /vsicurl/ URL (https)."""
    if protocol == "ftp":
        return str(_download_ftp(rel, tmp / rel.replace("/", "_")))
    return f"/vsicurl/{HTTPS_BASE}/{rel}"


# --- reading ----------------------------------------------------------------------------------


def _overlap(centres, half: float, lo: float, hi: float):
    """Indices of cells that overlap (lo, hi), not only touch it."""
    import numpy as np

    eps = 1e-6
    return np.nonzero((centres + half > lo + eps) & (centres - half < hi - eps))[0]


def read_window(source: str, bbox):
    """Read the cells overlapping bbox (all cells without one): (values, lats, lons)."""
    import numpy as np
    import rasterio
    from rasterio.windows import Window as RWindow

    env = {
        "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
        "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif",
        "GDAL_HTTP_MAX_RETRY": "3",
        "GDAL_HTTP_RETRY_DELAY": "2",
        "GDAL_HTTP_USERAGENT": _USER_AGENT,
    }
    with rasterio.Env(**env), rasterio.open(source) as src:
        res = round(src.transform.a, 6)
        x0, y0 = round(src.transform.c, 6), round(src.transform.f, 6)
        lats = np.round(y0 - res * (np.arange(src.height) + 0.5), 4)
        lons = np.round(x0 + res * (np.arange(src.width) + 0.5), 4)
        rows = np.arange(src.height)
        cols = np.arange(src.width)
        if bbox is not None:
            north, west, south, east = bbox
            rows = _overlap(lats, res / 2, south, north)
            if west <= east:
                cols = _overlap(lons, res / 2, west, east)
            else:  # crosses the antimeridian: west part, then east part shifted past 180
                cols = np.concatenate(
                    [_overlap(lons, res / 2, west, 180.0), _overlap(lons, res / 2, -180.0, east)]
                )
            if rows.size == 0 or cols.size == 0:
                raise UsageError(
                    f"--bbox {north}/{west}/{south}/{east} holds no CHIRPS-GEFS cells "
                    "(the grid covers 60S-60N)."
                )
        # Files are stored in one-row strips, so reading whole rows costs no more than a window.
        r0, r1 = int(rows.min()), int(rows.max()) + 1
        values = src.read(1, window=RWindow(0, r0, src.width, r1 - r0))[:, cols]
    lon_out = lons[cols].copy()
    if bbox is not None and bbox[1] > bbox[3]:
        lon_out[lon_out < bbox[1] - res] += 360.0
    values = values.astype("float32")
    values[values <= NODATA_BELOW] = np.nan
    return values, lats[r0:r1], lon_out


def _fetch_one(paths: list[str], protocol: str, bbox, tmp: Path):
    """Read the first candidate path that exists; the source path is returned with the data."""
    for rel in paths:
        try:
            source = open_source(rel, protocol, tmp)
        except _Missing:
            continue
        try:
            values, lats, lons = read_window(source, bbox)
        except UsageError:
            raise
        except Exception as exc:  # rasterio raises RasterioIOError for a missing HTTPS file
            msg = str(exc)
            if protocol == "https" and ("404" in msg or "No such file" in msg):
                continue
            raise DataError(f"could not read {rel}: {exc}") from exc
        finally:
            if protocol == "ftp":
                Path(source).unlink(missing_ok=True)
        print(f"  read {rel}", file=sys.stderr)
        return rel, values, lats, lons
    tried = f" (also tried {', '.join(paths[:-1])})" if len(paths) > 1 else ""
    raise DataError(
        f"CHIRPS-GEFS file not found: {paths[-1]}{tried}. Check the issue date with --probe-latest."
    )


# --- probe ------------------------------------------------------------------------------------


_DATE_FILE = re.compile(r"^c3g_(\d{4})\.(\d{2})\.(\d{2})\.tif$")
_PERIOD_FILE = re.compile(r"^c3g_(\d{4})\.(\d{2})\.(\d)\.tif$")


def _digits_desc(names: list[str]) -> list[str]:
    return sorted((n for n in names if n.isdigit()), reverse=True)


def _latest_dated(names: list[str]) -> dt.date | None:
    found = [dt.date(*map(int, m.groups())) for n in names if (m := _DATE_FILE.match(n))]
    return max(found) if found else None


def find_latest(product: str, lead: int, protocol: str) -> dt.date | None:
    """Latest issue date with files published for one product (one lead for pentad)."""
    if product == "daily":
        for year in _digits_desc(list_dir("daily/global", protocol))[:2]:
            for month in _digits_desc(list_dir(f"daily/global/{year}", protocol)):
                for day in _digits_desc(list_dir(f"daily/global/{year}/{month}", protocol)):
                    names = list_dir(f"daily/global/{year}/{month}/{day}", protocol)
                    # A folder still being written holds fewer than 16 leads.
                    if sum(bool(_DATE_FILE.match(n)) for n in names) >= DAILY_LEADS:
                        return dt.date(int(year), int(month), int(day))
        return None
    if product in RUNNING:
        base = f"{RUNNING[product][0]}/global/data"
        for year in _digits_desc(list_dir(base, protocol))[:2]:
            latest = _latest_dated(list_dir(f"{base}/{year}", protocol))
            if latest:
                return latest
        return None
    if product == "16day":
        for year in _digits_desc(list_dir("16_day", protocol))[:2]:
            for month in _digits_desc(list_dir(f"16_day/{year}", protocol)):
                latest = _latest_dated(list_dir(f"16_day/{year}/{month}", protocol))
                if latest:
                    return latest
        return None
    starts = PENTAD_STARTS if product == "pentad" else DEKAD_STARTS
    names = list_dir(f"{product}_lead_{lead}/global/data", protocol)
    periods = [tuple(map(int, m.groups())) for n in names if (m := _PERIOD_FILE.match(n))]
    if not periods:
        return None
    year, month, idx = _shift_period(*max(periods), -lead, starts)
    return _period_start(year, month, idx, starts)


# --- dataset ----------------------------------------------------------------------------------


def _build(product, init, lead, region, results, variables):
    """Assemble the forecast Dataset from {var: [(window, rel, values, lats, lons)]}."""
    import numpy as np
    import xarray as xr
    from weather_skills_core.cf import stamp_cf_attrs
    from weather_skills_core.units import stamp_data_interval

    data_vars = {}
    first = results[variables[0]]
    lats, lons = first[0][3], first[0][4]
    steps = [np.timedelta64(w.step_days, "D").astype("timedelta64[ns]") for w, *_ in first]
    for var in variables:
        parts = results[var]
        for _w, rel, _v, la, lo in parts:
            if (
                la.shape != lats.shape
                or lo.shape != lons.shape
                or not (np.allclose(la, lats) and np.allclose(lo, lons))
            ):
                raise DataError(f"{rel} is on a different grid from {first[0][1]}")
        # Files hold window totals in mm; the standard is a mean rate over the window.
        stack = np.stack([v / w.days for w, _r, v, _la, _lo in parts])
        data_vars[var] = (("step", "latitude", "longitude"), stack)

    ds = xr.Dataset(data_vars, coords={"step": steps, "latitude": lats, "longitude": lons})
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

    days = first[0][0].days
    for var in variables:
        attrs = ds[var].attrs
        attrs["units"] = "mm day-1"
        if var == "precip":
            attrs["standard_name"] = "lwe_precipitation_rate"
            attrs["long_name"] = "Precipitation"
        else:
            attrs["long_name"] = "Precipitation anomaly"
            attrs["comment"] = "forecast minus the CHIRPS3-GEFS climatology of the same window"
        if days > 1:
            # Each file is one aggregate over the window: a mean rate once divided by its length.
            attrs["aggregation_period"] = f"{days} day"
            attrs["cell_methods"] = "time: mean"

    ds = stamp_data_interval(ds, period=f"{days} day")
    ds.attrs.update(
        Conventions="CF-1.13",
        title=f"CHIRPS3-GEFS {product} precipitation forecast",
        source="CHC CHIRPS-GEFS v3: GEFS v12 bias-corrected to CHIRPS3, downscaled with IMERG",
        references="https://data.chc.ucsb.edu/products/CHIRPS-GEFS/v3/README.txt",
        weather_skills_source="chirps-gefs",
        product=product,
        initialization_date=init.isoformat(),
        source_region=region,
    )
    if product in ("pentad", "dekad"):
        ds.attrs["lead"] = lead
    stamp_cf_attrs(ds)
    return ds


def _variables(variable) -> list[str]:
    wanted = list(dict.fromkeys(variable)) if variable else ["precip"]
    unknown = [v for v in wanted if v not in VARIABLES]
    if unknown:
        raise UsageError(f"unknown variable(s) {unknown}; choose from: {', '.join(VARIABLES)}")
    return wanted


@weather_skill(name="chirps-gefs-fetch", version=_SKILL_VERSION)
@weather_skill.argument("--date", help="Forecast issue date YYYY-MM-DD (required unless probing).")
@weather_skill.argument(
    "--product",
    choices=list(PRODUCTS),
    default="daily",
    help="daily (16 daily leads), 5day/10day/15day/16day totals from the issue date, "
    "pentad or dekad (CHIRPS calendar periods). Default: daily.",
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
    help="precip (default) and/or precip_anomaly; repeat for both.",
)
@weather_skill.argument(
    "--protocol",
    choices=list(PROTOCOLS),
    default="ftp",
    help="ftp downloads whole files; https reads only the bbox rows. Default: ftp.",
)
@weather_skill.argument(
    "--workers", type=int, default=DEFAULT_WORKERS, help="Concurrent downloads. Default: 4."
)
@weather_skill.argument(
    "--probe-latest",
    nargs="?",
    const="",
    metavar="PRODUCT",
    probe=True,
    help="Print the latest issue date for PRODUCT (default --product) and exit.",
)
def fetch(date, product, lead, bbox, variable, protocol, workers, probe_latest, **kwargs):
    """Fetch one CHC CHIRPS-GEFS precipitation forecast for an issue date as a weather-skills Zarr."""
    if probe_latest is not None:
        product = probe_latest or product
        if product not in PRODUCTS:
            raise UsageError(f"unknown product {product!r}; choose from: {', '.join(PRODUCTS)}")
        if product == "pentad" and lead not in PENTAD_LEADS:
            raise UsageError("--lead for pentad must be 0, 1 or 2.")
        latest = find_latest(product, lead if product == "pentad" else 0, protocol)
        print(latest.isoformat() if latest else "none")
        if latest:
            age = (dt.datetime.now(dt.UTC).date() - latest).days
            print(f"latest {product} issue date {latest} is {age} days old.", file=sys.stderr)
        return None

    if date is None:
        raise UsageError("--date is required unless --probe-latest is set.")
    if workers < 1:
        raise UsageError("--workers must be >= 1.")
    init: dt.date = date
    variables = _variables(variable)
    _check_request(product, init, lead, variables)
    region = _region_for(bbox)

    jobs = [
        (var, window, paths)
        for var in variables
        for window, paths in plan(
            product, init, lead, "data" if var == "precip" else "anom", region
        )
    ]
    print(
        f"CHIRPS-GEFS {product} issued {init}: {len(jobs)} file(s) over {protocol} ({region})",
        file=sys.stderr,
    )
    with (
        tempfile.TemporaryDirectory(prefix="chirps-gefs-") as tmpdir,
        ThreadPoolExecutor(max_workers=workers) as pool,
    ):
        futures = [
            pool.submit(_fetch_one, paths, protocol, bbox, Path(tmpdir)) for *_x, paths in jobs
        ]
        fetched = [f.result() for f in futures]
    results: dict[str, list] = {v: [] for v in variables}
    for (var, window, _paths), (rel, values, lats, lons) in zip(jobs, fetched, strict=True):
        results[var].append((window, rel, values, lats, lons))
    return _build(product, init, lead, region, results, variables)


if __name__ == "__main__":
    fetch()
