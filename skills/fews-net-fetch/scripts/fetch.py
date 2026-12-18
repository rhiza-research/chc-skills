# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "certifi",
#   "numpy",
#   "pandas",
#   "rasterio",
#   "xarray",
# ]
# ///
"""Fetch FEWS NET dekadal crop water (WRSI) or eVIIRS NDVI grids for a date range as a weather-skills Zarr."""

from __future__ import annotations

import datetime as dt
import http.client
import io
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
import warnings
import zipfile
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

from weather_skills_core import DataError, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

BASE = "https://edcintl.cr.usgs.gov/downloads/sciweb1/shared/fews/web/africa"
_USER_AGENT = "weather-skills fews-net-fetch"
RETRY_SLEEPS_S = (10, 30)

# Water Requirement Satisfaction Index (WRSI) runs: season code -> (region, folder, crop, season).
WRSI_SEASONS = {
    "sa": ("southern", "southern", "maize", "Oct-May"),
    "wa": ("west", "west", "millet", "May-Nov"),
    "w1": ("west", "west1", "rangeland", "May-Nov"),
    "ee": ("east", "easte", "maize", "Mar-Nov long rains"),
    "et": ("east", "eastt", "maize", "Oct-Feb short rains"),
    "ek": ("east", "eastk", "sorghum", "Mar-Sep belg"),
    "el": ("east", "eastl", "grains", "Mar-Nov long rains"),
    "e1": ("east", "east1", "rangeland", "Sep-Jan short rains"),
    "e2": ("east", "east2", "rangeland", "Feb-Jul long rains"),
}
DEFAULT_SEASON = {"southern": "sa", "west": "wa", "east": "ee"}
NDVI_REGION_CODE = {"southern": "sa", "west": "wa", "east": "ea"}


class Layer(NamedTuple):
    product: str  # wrsi or ndvi
    code: str  # WRSI layer letters, or the NDVI folder
    suffix: str  # NDVI file-name suffix
    units: str
    long_name: str


LAYERS = {
    "wrsi": Layer("wrsi", "do", "", "%", "current water requirement satisfaction index"),
    "wrsi_extended": Layer(
        "wrsi",
        "eo",
        "",
        "%",
        "extended WRSI: end-of-season WRSI with average rainfall after this dekad",
    ),
    "wrsi_anomaly": Layer(
        "wrsi", "er", "", "%", "extended WRSI as a percentage of the median WRSI"
    ),
    "wrsi_anomaly_prev_year": Layer(
        "wrsi", "ep", "", "%", "extended WRSI as a percentage of the previous year's WRSI"
    ),
    "soil_water": Layer(
        "wrsi", "dw", "", "%", "soil water index at the end of the dekad, percent of capacity"
    ),
    "season_progress": Layer(
        "wrsi", "dl", "", "%", "season progress: elapsed fraction of the length of growing period"
    ),
    "sos": Layer("wrsi", "dt", "", "1", "start of season, dekad of the year (1-36)"),
    "sos_anomaly": Layer(
        "wrsi",
        "dd",
        "",
        "dekad",
        "start of season relative to average, dekads early (+) or late (-)",
    ),
    "ndvi": Layer("ndvi", "temporallysmoothedndvi", "", "1", "temporally smoothed NDVI"),
    "ndvi_anomaly": Layer(
        "ndvi", "meananomaly", "ltmean", "1", "NDVI minus the 2003-2022 mean of the same dekad"
    ),
    "ndvi_pct_of_mean": Layer(
        "ndvi", "percentofmean", "pct", "%", "NDVI as a percentage of the 2003-2022 mean"
    ),
    "ndvi_diff_prev_year": Layer(
        "ndvi",
        "differencepreviousyear",
        "dif",
        "1",
        "NDVI minus the same dekad of the previous year",
    ),
}
# WRSI season-status codes, shared by every layer except sos and sos_anomaly.
NO_START, YET_TO_START = 253, 254


def _ssl_context():
    import certifi

    return ssl.create_default_context(cafile=certifi.where())


def _get(url: str, *, missing_ok: bool = False) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    for attempt, pause in enumerate((*RETRY_SLEEPS_S, None)):
        try:
            with urllib.request.urlopen(req, timeout=300, context=_ssl_context()) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and missing_ok:
                return None
            if exc.code not in (429, 500, 502, 503, 504) or pause is None:
                raise DataError(f"{url}: HTTP {exc.code}") from None
        # IncompleteRead: the server drops the connection partway through a 70 MB zip.
        except (
            urllib.error.URLError,
            TimeoutError,
            ConnectionError,
            http.client.IncompleteRead,
        ) as exc:
            if pause is None:
                raise DataError(f"{url}: {getattr(exc, 'reason', exc)}") from None
        print(f"  retry {attempt + 1} for {url.rsplit('/', 1)[-1]} in {pause} s", file=sys.stderr)
        time.sleep(pause)
    raise AssertionError("unreachable")


# --- dekads -------------------------------------------------------------------------------


def dekad_index(day: dt.date) -> int:
    """Dekad of the year, 1-36: days 1-10, 11-20 and 21-end of each month."""
    return (day.month - 1) * 3 + min((day.day - 1) // 10, 2) + 1


def dekad_start(year: int, dekad: int) -> dt.date:
    return dt.date(year, (dekad - 1) // 3 + 1, ((dekad - 1) % 3) * 10 + 1)


def dekad_end(year: int, dekad: int) -> dt.date:
    """First day after the dekad."""
    if dekad == 36:
        return dt.date(year + 1, 1, 1)
    return dekad_start(year, dekad + 1)


def dekads_between(start: dt.date, end: dt.date) -> list[tuple[int, int]]:
    """Every (year, dekad) overlapping start..end inclusive."""
    year, k = start.year, dekad_index(start)
    out = []
    while dekad_start(year, k) <= end:
        out.append((year, k))
        year, k = (year + 1, 1) if k == 36 else (year, k + 1)
    return out


# --- URLs ---------------------------------------------------------------------------------


def _folder(product: str, region: str, season: str, var: str | None = None) -> str:
    if product == "wrsi":
        reg, folder = WRSI_SEASONS[season][:2]
        return f"{BASE}/{reg}/dekadal/wrsi-chirps-etos/{folder}/downloads/dekadal"
    return f"{BASE}/{region}/dekadal/evmodis/ndvi/{LAYERS[var].code}/downloads/dekadal"


def _file(product: str, region: str, season: str, year: int, dekad: int, var=None) -> str:
    if product == "wrsi":
        return f"w{year}{dekad:02d}{season}.zip"
    return f"{NDVI_REGION_CODE[region]}{year}{dekad:02d}{LAYERS[var].suffix}.zip"


def _file_pattern(product: str, region: str, season: str, var=None) -> re.Pattern:
    if product == "wrsi":
        return re.compile(rf"w(\d{{4}})(\d{{2}}){season}\.zip")
    return re.compile(rf"{NDVI_REGION_CODE[region]}(\d{{4}})(\d{{2}}){LAYERS[var].suffix}\.zip")


def latest_dekad(product, region, season, var=None) -> tuple[int, int] | None:
    listing = _get(_folder(product, region, season, var) + "/", missing_ok=True)
    if listing is None:
        return None
    found = _file_pattern(product, region, season, var).findall(listing.decode("utf-8", "replace"))
    if not found:
        return None
    year, dekad = max((int(y), int(d)) for y, d in found)
    return year, dekad


# --- decoding -----------------------------------------------------------------------------


def _tif_member(zf: zipfile.ZipFile, endings: tuple[str, ...]) -> str:
    names = [n for n in zf.namelist() if n.lower().endswith(endings)]
    if not names:
        wanted = " or ".join(f"*{e}" for e in endings)
        raise DataError(f"no {wanted} in the zip (members: {', '.join(zf.namelist())})")
    return names[0]


def read_window(tif: bytes, bbox):
    """GeoTIFF bytes -> (raw values, lats ascending, lons ascending) inside bbox."""
    import numpy as np
    from rasterio.io import MemoryFile
    from rasterio.windows import Window

    with MemoryFile(tif) as mem, mem.open() as src:
        t = src.transform
        if t.b != 0 or t.d != 0 or t.e >= 0:
            raise DataError("the GeoTIFF is not a north-up lat/lon grid")
        lons = t.c + t.a * (np.arange(src.width) + 0.5)
        lats = t.f + t.e * (np.arange(src.height) + 0.5)
        rows = np.arange(src.height)
        cols = np.arange(src.width)
        if bbox is not None:
            north, west, south, east = bbox
            if west > east:
                raise UsageError("--bbox crossing the antimeridian is not supported over Africa.")
            rows = np.nonzero((lats >= south) & (lats <= north))[0]
            cols = np.nonzero((lons >= west) & (lons <= east))[0]
            if rows.size == 0 or cols.size == 0:
                raise UsageError(f"--bbox {north}/{west}/{south}/{east} is outside the grid.")
        window = Window(cols[0], rows[0], cols[-1] - cols[0] + 1, rows[-1] - rows[0] + 1)
        values = src.read(1, window=window)
    return values[::-1], lats[rows][::-1], lons[cols]


def decode(var: str, raw):
    """Raw file values -> (physical values with NaN, season status or None).

    Status: 0 season started, 1 no start yet and late, 2 yet to start, NaN outside the model mask.
    """
    import numpy as np

    raw = raw.astype("int32")
    layer = LAYERS[var]
    status = None
    if layer.product == "ndvi":
        bad = (raw == 0) | (raw > 250)  # 0 is masked water or no data, 255 the fill
        values = raw.astype("float32")
        if var != "ndvi_pct_of_mean":
            values = (values - 100.0) / 100.0
        values[bad] = np.nan
        return values, None

    nodata = (raw < 0) | (raw == 255)
    values = raw.astype("float32")
    status = np.where(nodata, np.nan, 0.0).astype("float32")
    if var == "sos":
        status[raw == 60] = 1
        values[(raw < 1) | (raw > 36)] = np.nan
    elif var == "sos_anomaly":
        status[raw == 150] = 2
        values = values - 100.0
        values[(raw < 50) | (raw > 149)] = np.nan
    else:
        status[raw == NO_START] = 1
        status[raw == YET_TO_START] = 2
        values[nodata | (raw >= NO_START)] = np.nan
    return values, status


def coarsen_block(values, lats, lons, factor: int):
    """NaN-aware block mean over factor x factor cells; ragged edges are dropped."""
    import numpy as np

    if factor == 1:
        return values, lats, lons
    ny, nx = (values.shape[0] // factor) * factor, (values.shape[1] // factor) * factor
    if ny == 0 or nx == 0:
        raise UsageError(f"--coarsen {factor} is larger than the selected grid.")
    blocks = values[:ny, :nx].reshape(ny // factor, factor, nx // factor, factor)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN blocks stay NaN
        out = np.nanmean(blocks, axis=(1, 3)).astype("float32")
    return (
        out,
        lats[:ny].reshape(-1, factor).mean(axis=1),
        lons[:nx].reshape(-1, factor).mean(axis=1),
    )


# --- fetching -----------------------------------------------------------------------------


def _fetch_zip(product, region, season, year, dekad, var, variables, bbox, factor):
    """One zip -> {var: (values, status, lats, lons)} or None when the dekad has no file."""
    url = f"{_folder(product, region, season, var)}/{_file(product, region, season, year, dekad, var)}"
    blob = _get(url, missing_ok=True)
    if blob is None:
        return None
    out = {}
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            for v in variables:
                if product == "wrsi":
                    endings = (f"{LAYERS[v].code}.tif",)
                else:
                    # The newest dekad's GeoTIFF carries an extra "m" (ea202634ltmeanm.tif);
                    # earlier dekads are named after the zip (ea202628ltmean.tif).
                    stem = _file(product, region, season, year, dekad, var).removesuffix(".zip")
                    endings = (f"{stem}.tif", f"{stem}m.tif")
                raw, lats, lons = read_window(zf.read(_tif_member(zf, endings)), bbox)
                values, status = decode(v, raw)
                values, la, lo = coarsen_block(values, lats, lons, factor)
                if factor > 1:
                    status = None  # a category map has no block mean
                out[v] = (values, status, la, lo)
    except (UsageError, DataError):
        raise
    except Exception as exc:
        raise DataError(f"could not read {url}: {exc}") from exc
    return out


@weather_skill(name="fews-net-fetch", version=_SKILL_VERSION)
@weather_skill.argument("--start-time", help="First day, YYYY-MM-DD (required unless probing).")
@weather_skill.argument("--end-time", help="Last day, YYYY-MM-DD (required unless probing).")
@weather_skill.argument("--bbox")
@weather_skill.argument(
    "--variable",
    "-v",
    action="append",
    choices=[
        "wrsi",
        "wrsi_extended",
        "wrsi_anomaly",
        "wrsi_anomaly_prev_year",
        "soil_water",
        "season_progress",
        "sos",
        "sos_anomaly",
        "ndvi",
        "ndvi_anomaly",
        "ndvi_pct_of_mean",
        "ndvi_diff_prev_year",
    ],
    help="WRSI layers (wrsi, wrsi_extended, wrsi_anomaly, ...) or NDVI layers (ndvi, ndvi_anomaly, ...).",
)
@weather_skill.argument(
    "--region",
    choices=["southern", "east", "west"],
    default="southern",
    help="FEWS NET Africa region. Default: southern.",
)
@weather_skill.argument(
    "--wrsi-season",
    choices=["sa", "wa", "w1", "ee", "et", "ek", "el", "e1", "e2"],
    help="WRSI run (crop and season); default sa, ee or wa for the region.",
)
@weather_skill.argument(
    "--coarsen",
    type=int,
    default=1,
    help="Average N x N cells (NaN-aware); e.g. 14 takes NDVI to about 0.05 deg. Default: 1.",
)
@weather_skill.argument("--workers", type=int, default=3, help="Concurrent downloads. Default: 3.")
@weather_skill.argument(
    "--probe-latest",
    action="store_true",
    probe=True,
    help="Print the start date of the latest dekad for the first -v variable and exit.",
)
def fetch(
    start_time,
    end_time,
    bbox,
    variable,
    region,
    wrsi_season,
    coarsen,
    workers,
    probe_latest,
    **kwargs,
):
    """Fetch FEWS NET dekadal crop water (WRSI) or eVIIRS NDVI grids for a date range as a weather-skills Zarr."""
    import numpy as np
    import pandas as pd
    import xarray as xr

    variables = list(dict.fromkeys(variable)) if variable else ["wrsi"]
    products = {LAYERS[v].product for v in variables}
    if len(products) > 1:
        raise UsageError(
            "WRSI and NDVI layers are on different grids (0.1 deg and 375 m); fetch them in "
            "separate calls."
        )
    product = products.pop()
    season = wrsi_season or DEFAULT_SEASON[region]
    if product == "wrsi" and WRSI_SEASONS[season][0] != region:
        raise UsageError(
            f"--wrsi-season {season} is a {WRSI_SEASONS[season][0]} Africa run; "
            f"pass --region {WRSI_SEASONS[season][0]}."
        )

    if probe_latest:
        latest = latest_dekad(product, region, season, variables[0])
        if latest is None:
            print("none")
            return None
        year, k = latest
        print(dekad_start(year, k).isoformat())
        last = dekad_end(year, k) - dt.timedelta(days=1)
        print(
            f"latest {variables[0]} ({region}): dekad {k} of {year}, "
            f"{dekad_start(year, k)} to {last}.",
            file=sys.stderr,
        )
        return None

    if start_time is None or end_time is None:
        raise UsageError("--start-time and --end-time are required unless --probe-latest is set.")
    if end_time < start_time:
        raise UsageError("--end-time is before --start-time.")
    if workers < 1 or coarsen < 1:
        raise UsageError("--workers and --coarsen must be >= 1.")

    dekads = dekads_between(start_time, end_time)
    # WRSI: one zip per dekad holds every layer. NDVI: one zip per layer and dekad.
    if product == "wrsi":
        jobs = [(y, k, None, variables) for y, k in dekads]
    else:
        jobs = [(y, k, v, [v]) for v in variables for y, k in dekads]
    per_file = "0.5 MB" if product == "wrsi" else "65-75 MB"
    print(
        f"FEWS NET {product} ({region}{', ' + season if product == 'wrsi' else ''}): "
        f"{', '.join(variables)}, {len(dekads)} dekad(s), up to {len(jobs)} file(s) of {per_file}",
        file=sys.stderr,
    )
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(
            pool.map(
                lambda j: _fetch_zip(
                    product, region, season, j[0], j[1], j[2], j[3], bbox, coarsen
                ),
                jobs,
            )
        )

    found = {}  # (year, dekad) -> {var: grid}
    for (year, k, _, _), res in zip(jobs, results, strict=True):
        if res is not None:
            found.setdefault((year, k), {}).update(res)
    if not found:
        latest = latest_dekad(product, region, season, variables[0])
        hint = f"dekad {latest[1]} of {latest[0]}" if latest else "unknown"
        season_note = (
            f" WRSI files exist only during the {WRSI_SEASONS[season][3]} season."
            if product == "wrsi"
            else ""
        )
        raise DataError(
            f"no FEWS NET {product} files from {start_time} to {end_time}; the latest is {hint}."
            + season_note
        )
    missing = len(dekads) - len(found)
    if missing:
        print(f"WARNING: {missing} dekad(s) without files skipped.", file=sys.stderr)

    keys = sorted(found)
    first = next(iter(found[keys[0]].values()))
    lats, lons = first[2], first[3]
    shape = (len(keys), lats.size, lons.size)
    cubes = {v: np.full(shape, np.nan, dtype="float32") for v in variables}
    status = np.full(shape, np.nan, dtype="float32") if product == "wrsi" and coarsen == 1 else None
    for i, key in enumerate(keys):
        for v, (values, st, la, _) in found[key].items():
            if values.shape != shape[1:] or not np.allclose(la, lats):
                raise DataError(f"{v} for dekad {key[1]} of {key[0]} is on a different grid.")
            cubes[v][i] = values
            if status is not None and st is not None and np.isnan(status[i]).all():
                status[i] = st

    times = pd.DatetimeIndex([dekad_start(y, k) for y, k in keys]).values.astype("datetime64[ns]")
    ends = pd.DatetimeIndex([dekad_end(y, k) for y, k in keys]).values.astype("datetime64[ns]")
    dims = ("time", "latitude", "longitude")
    data = {}
    for v in variables:
        layer = LAYERS[v]
        attrs = {"units": layer.units, "long_name": layer.long_name}
        if product == "wrsi":
            attrs["comment"] = "state at the end of the dekad"
        else:
            attrs["comment"] = "eVMOD/eVIIRS 375 m dekadal composite"
        data[v] = xr.DataArray(cubes[v], dims=dims, attrs=attrs)
    if status is not None:
        data["season_status"] = xr.DataArray(
            status,
            dims=dims,
            attrs={
                "units": "1",
                "long_name": "WRSI season status",
                "flag_values": "0 1 2",
                "flag_meanings": "season_started no_start_late yet_to_start",
            },
        )
    out = xr.Dataset(
        data,
        coords={
            "time": times,
            "latitude": lats,
            "longitude": lons,
            "dekad": ("time", np.array([k for _, k in keys], dtype="int16")),
            "time_bounds": (("time", "nv"), np.stack([times, ends], axis=1)),
        },
    )
    out["time"].attrs.update(standard_name="time", axis="T", bounds="time_bounds")
    out["dekad"].attrs.update(long_name="dekad of the year (1-36)")
    out["latitude"].attrs.update(standard_name="latitude", units="degrees_north", axis="Y")
    out["longitude"].attrs.update(standard_name="longitude", units="degrees_east", axis="X")
    if product == "wrsi":
        crop, months = WRSI_SEASONS[season][2:]
        title = f"FEWS NET WRSI, {region} Africa {crop} ({months}), CHIRPS rainfall + ETos"
        refs = (
            "Senay, G. B. and Verdin, J. (2003), Can. J. Remote Sens. 29(6): 687-692; "
            "Verdin, J. and Klaver, R. (2002), Hydrol. Process. 16: 1617-1630."
        )
        grid = "0.1 degree"
    else:
        title = f"FEWS NET eVMOD/eVIIRS NDVI, {region} Africa"
        refs = "USGS EROS FEWS NET expedited VIIRS (eVIIRS) NDVI, continuous with eMODIS."
        grid = "0.003619 degree (375 m)"
    if coarsen > 1:
        grid += f", block-averaged {coarsen} x {coarsen}"
    out.attrs.update(
        weather_skills_source="fews-net",
        title=title,
        grid=grid,
        region=region,
        source_url=_folder(product, region, season, variables[0]) + "/",
        references=refs,
    )
    if product == "wrsi":
        out.attrs["wrsi_season"] = season
    return out


if __name__ == "__main__":
    fetch()
