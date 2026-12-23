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
from pathlib import Path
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


# --- published graphics (USGS map PNGs) ---------------------------------------------------


def pentad_of(day: dt.date) -> int:
    """CHIRPS pentad of the year, 1-72 (days 1-5, 6-10, 11-15, 16-20, 21-25, 26-end)."""
    return (day.month - 1) * 6 + min((day.day - 1) // 5, 5) + 1


def _graphics_folder(product, region, season, var, pentadal: bool) -> str:
    if product == "wrsi":
        return _folder(product, region, season).replace(
            "/downloads/dekadal", f"/{LAYERS[var].code}/graphics/"
        )
    if pentadal:
        return f"{BASE}/{region}/pentadal/eviirs/ndvi/{LAYERS[var].code}/graphics/"
    return f"{BASE}/{region}/dekadal/evmodis/ndvi/{LAYERS[var].code}/graphics/"


# eVIIRS 5-day-step products name the mean anomaly "stmean" (2012-2021) instead of "ltmean".
PENTADAL_SUFFIX = {"": "", "ltmean": "stmean", "pct": "pct", "dif": "dif"}


def _graphic_pattern(
    product, region, season, var, day: dt.date | None, pentadal: bool
) -> re.Pattern:
    if product == "wrsi":
        stamp = rf"{day.year}{dekad_index(day):02d}" if day else r"(\d{4})(\d{2})"
        return re.compile(rf"[a-z]{{2}}{season}{stamp}{LAYERS[var].code}\.png")
    rc = NDVI_REGION_CODE[region]
    if pentadal:
        suffix = PENTADAL_SUFFIX[LAYERS[var].suffix]
        stamp = rf"{day:%y}{pentad_of(day):02d}" if day else r"(\d{2})(\d{2})"
        return re.compile(rf"{rc}{stamp}{suffix}\.png")
    stamp = rf"{day.year}{dekad_index(day):02d}" if day else r"(\d{4})(\d{2})"
    return re.compile(rf"{rc}{stamp}{LAYERS[var].suffix}\.png")


def _list_names(url: str) -> list[str]:
    listing = _get(url, missing_ok=True)
    if listing is None:
        raise DataError(f"no graphics folder at {url}")
    return re.findall(r'href="([^"/?]+\.png)"', listing.decode("utf-8", "replace"))


def fetch_graphic(product, region, season, var, day, pentadal, output):
    """Write the USGS-published map PNG for one layer and dekad (or eVIIRS 10-day period)."""
    from pathlib import Path

    folder = _graphics_folder(product, region, season, var, pentadal)
    pattern = _graphic_pattern(product, region, season, var, day, pentadal)
    names = sorted(n for n in _list_names(folder) if pattern.fullmatch(n))
    if not names:
        raise DataError(f"no {var} graphic matching {pattern.pattern} in {folder}")
    if day is None:
        # newest by its date stamp (file names sort by year and dekad / period)
        names.sort(key=lambda n: pattern.fullmatch(n).groups())
    url = folder + names[-1]
    blob = _get(url)
    if blob[:8] != b"\x89PNG\r\n\x1a\n":
        raise DataError(f"{url} is not a PNG")
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(blob)
    print(f"source: {url}", file=sys.stderr)
    if pentadal:
        m = re.search(r"(\d{2})(\d{2})[a-z]*\.png$", names[-1])
        year, per = 2000 + int(m.group(1)), int(m.group(2))
        end_month, k = (per - 1) // 6 + 1, (per - 1) % 6
        print(
            f"period {per}: the 10 days ending with pentad {per} ({year}-{end_month:02d}, pentad {k + 1} of the month)",
            file=sys.stderr,
        )
    else:
        m = re.search(r"(\d{4})(\d{2})[a-z]*\.png$", names[-1])
        y, k = int(m.group(1)), int(m.group(2))
        print(
            f"dekad {k} of {y}: {dekad_start(y, k)} to {dekad_end(y, k) - dt.timedelta(days=1)}",
            file=sys.stderr,
        )
    return out


# --- USGS FEWS NET Data Portal COG layers ---------------------------------------------------

COG_BASE = "https://dmsdata.cr.usgs.gov/cogs/fews"


def cog_granules(layer: str) -> list[tuple[str, dt.date, dt.date]]:
    """(file name, first day, last day) of every granule in a COG layer folder."""
    listing = _get(f"{COG_BASE}/{layer}/", missing_ok=True)
    if listing is None:
        raise UsageError(
            f"no USGS COG layer {layer!r}; layer names are in "
            "https://edcintl.cr.usgs.gov/geoengine5/rest/version/5.0/config (e.g. "
            "soilmoisture-0-100cm_global_month_pctm, eviirs-ndvi_africa_pentad_anom)."
        )
    out = []
    for name, a, b in re.findall(
        r'href="([a-z]+_(\d{8})_(\d{8})\.tiff?)"', listing.decode("utf-8", "replace")
    ):
        out.append(
            (
                name,
                dt.datetime.strptime(a, "%Y%m%d").replace(tzinfo=dt.UTC).date(),
                dt.datetime.strptime(b, "%Y%m%d").replace(tzinfo=dt.UTC).date(),
            )
        )
    return sorted(set(out), key=lambda g: g[1])


PRELIM = "-prelim"
LATEST = "-latest"
# final layers with a -prelim twin on the portal (checked 2026-12-23)
PRELIM_BASES = ("soilmoisture-0-100cm", "soilmoisture-0-10cm", "fldas-runoff")


def layer_base(layer: str) -> tuple[str, str, str]:
    """(product without -latest / -prelim, which of the two it had or "", the rest of the name)."""
    product, _, rest = layer.partition("_")
    for kind in (LATEST, PRELIM):
        if product.endswith(kind):
            return product.removesuffix(kind), kind, rest
    return product, "", rest


def layer_granules(layer: str) -> list[tuple[str, dt.date, dt.date, str]]:
    """(file, first day, last day, layer folder) of a layer.

    <product>-latest_<rest> joins the final layer <product>_<rest> with the preliminary periods
    of <product>-prelim_<rest> after its last period (CHIRPS, FLDAS soil moisture and runoff).
    """
    base, kind, rest = layer_base(layer)
    if kind != LATEST:
        return [(*g, layer) for g in cog_granules(layer)]
    final = [(*g, f"{base}_{rest}") for g in cog_granules(f"{base}_{rest}")]
    final_end = final[-1][2] if final else dt.date.min
    prelim = [
        (*g, f"{base}{PRELIM}_{rest}")
        for g in cog_granules(f"{base}{PRELIM}_{rest}")
        if g[1] > final_end
    ]
    return final + prelim


# --- any published USGS map family, from the bundled catalog ----------------------------------

CATALOG = Path(__file__).resolve().parent.parent / "data" / "usgs_graphics.json"
MONTH_ABBR = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def load_catalog() -> dict:
    import json

    return json.loads(CATALOG.read_text(encoding="utf-8"))


def _month_end(year: int, month: int) -> dt.date:
    return dt.date(year + (month == 12), month % 12 + 1, 1) - dt.timedelta(days=1)


def _two_digit_year(yy: str) -> int:
    """USGS names write 1999 as 99 and 2026 as 26: a year past next year is in the 1900s."""
    year = 2000 + int(yy)
    return year if year <= dt.datetime.now(dt.UTC).year + 1 else year - 100


def graphic_period(m: re.Match) -> tuple[dt.date, dt.date]:
    """(first day, last day) a catalog file name stands for, from the period groups its regex captured."""
    g = {k: v for k, v in m.groupdict().items() if v is not None}
    if "ym" in g:
        ym = g["ym"]
        year, month = (
            (_two_digit_year(ym[:2]), int(ym[2:])) if len(ym) == 4 else (int(ym[:4]), int(ym[4:]))
        )
        return dt.date(year, month, 1), _month_end(year, month)
    year = int(g["yyyy"]) if "yyyy" in g else _two_digit_year(g["yy"])
    if "yyyy2" in g and "smm" in g and "mm" in g and int(g["mm"]) < int(g["smm"]):
        year = int(g["yyyy2"])  # a season across New Year: the end month is in the second year
    if "pentad" in g:
        p = int(g["pentad"])
        month, k = (p - 1) // 6 + 1, (p - 1) % 6
        first = dt.date(year, month, 5 * k + 1)
        return first, (_month_end(year, month) if k == 5 else first + dt.timedelta(days=4))
    if "dekad" in g:
        k = int(g["dekad"])
        return dekad_start(year, k), dekad_end(year, k) - dt.timedelta(days=1)
    if "mon" in g:
        month = MONTH_ABBR.index(g["mon"]) + 1
        day = dt.date(year, month, int(g["dd"]))
        return day, day
    month = int(g["mm"]) if "mm" in g else None
    if "dk" in g:
        first = dt.date(year, month, 1 + 10 * (int(g["dk"]) - 1))
        return first, (_month_end(year, month) if g["dk"] == "3" else first + dt.timedelta(days=9))
    if "dd" in g:
        day = dt.date(year, month, int(g["dd"]))
        return day, day
    if "doy" in g:
        day = dt.date(year, 1, 1) + dt.timedelta(days=int(g["doy"]) - 1)
        return day, day
    if month:
        return dt.date(year, month, 1), _month_end(year, month)
    raise DataError(f"cannot read a period from {m.string}")


def _resolve_geo(catalog: dict, geo: str) -> str:
    geo = geo.strip("/").lower()
    return catalog["geo_aliases"].get(geo, geo)


def list_graphics_fn(family: str | None, geo: str | None) -> None:
    cat = load_catalog()
    fams = cat["families"]
    if not family:
        for key, fam in fams.items():
            print(f"{key}\t{fam['title']}\t[{', '.join(fam['options']) or 'no options'}]")
        print(
            f"geographies (--geo): {', '.join(cat['geo_aliases'])} or any path under {cat['base']}",
            file=sys.stderr,
        )
        return
    if family not in fams:
        raise UsageError(f"unknown --usgs-graphic {family!r}; one of {', '.join(fams)}.")
    fam = fams[family]
    print(f"# {family}: {fam['title']}")
    if fam.get("note"):
        print(f"# {fam['note']}")
    want = _resolve_geo(cat, geo) if geo else None
    for g, opts in fam["geos"].items():
        if want and g != want:
            continue
        print(g + "\t" + "  ".join(f"{n}={','.join(v)}" for n, v in opts.items()))


def fetch_usgs_graphic(family: str, geo: str | None, opts: list[str] | None, day, output) -> Path:
    cat = load_catalog()
    fams = cat["families"]
    if family not in fams:
        raise UsageError(
            f"unknown --usgs-graphic {family!r}; one of {', '.join(fams)} (--list-graphics)."
        )
    fam = fams[family]
    if not geo:
        if len(fam["geos"]) == 1:
            geo = next(iter(fam["geos"]))
        else:
            raise UsageError(f"--usgs-graphic {family} needs --geo: {', '.join(fam['geos'])}.")
    geo = _resolve_geo(cat, geo)
    known = fam["geos"].get(geo, {})
    if geo not in fam["geos"]:
        print(
            f"WARNING: the catalog lists no active {family} maps for {geo}; trying anyway.",
            file=sys.stderr,
        )
    given = {}
    for o in opts or []:
        if "=" not in o:
            raise UsageError(f"--opt takes NAME=VALUE, got {o!r}.")
        k, v = o.split("=", 1)
        if k not in fam["options"]:
            raise UsageError(
                f"{family} has no option {k!r}; its options: {', '.join(fam['options']) or 'none'}."
            )
        given[k] = v
    values = {}
    for name, choices in fam["options"].items():
        v = given.get(name)
        here = known.get(name)
        if v is None:
            if here and len(here) == 1:
                v = here[0]
            else:
                raise UsageError(
                    f"{family} needs --opt {name}=VALUE"
                    + (
                        f": {', '.join(here)} for {geo}."
                        if here
                        else f" ({', '.join(choices or [])})."
                    )
                )
        if choices and v not in choices:
            raise UsageError(f"--opt {name} is one of {', '.join(choices)}.")
        values[name] = fam["fragments"][name][v] if name in fam["fragments"] else v
    file_rx = re.compile(fam["file"])
    exclude = re.compile(fam["exclude"]) if fam.get("exclude") else None
    tried = []
    for template in fam["path"]:
        rel = template.format(**values).replace("//", "/")
        folder = f"{cat['base']}{geo}/{rel}"
        listing = _get(folder, missing_ok=True)
        tried.append(folder)
        if listing is None:
            continue
        names = set(re.findall(r'href="([^"?/]+\.png)"', listing.decode("utf-8", "replace")))
        dated = []
        for n in names:
            m = file_rx.fullmatch(n)
            if m and not (exclude and exclude.search(n)):
                first, last = graphic_period(m)
                dated.append((last, first, n))
        if not dated:
            raise DataError(f"no file in {folder} matches the {family} pattern {fam['file']}.")
        if day is not None:
            dated = [d for d in dated if d[0] <= day]
            if not dated:
                raise DataError(f"no {family} map in {folder} ends on or before {day}.")
        last, first, name = max(dated)
        body = _get(folder + name)
        if body[:8] != b"\x89PNG\r\n\x1a\n":
            raise DataError(f"{folder}{name} is not a PNG.")
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(body)
        print(f"source: {folder}{name}", file=sys.stderr)
        span = f"{first}" if first == last else f"{first} to {last}"
        print(
            f"period: {span}"
            + (f" ({fam['note']})" if fam.get("note") and family.startswith("ndvi-pent") else ""),
            file=sys.stderr,
        )
        return output
    raise DataError(
        f"no {family} folder for {geo} with {values}: tried {', '.join(tried)}. "
        f"See --list-graphics --usgs-graphic {family}."
    )


PORTAL_CONFIG = "https://edcintl.cr.usgs.gov/geoengine5/rest/version/5.0/config"


def portal_layer_info(layer: str) -> dict | None:
    """The USGS Data Portal's description of a layer (title, units, period), or None."""
    import json

    raw = _get(PORTAL_CONFIG, missing_ok=True)
    if raw is None:
        return None

    def find(o):
        if isinstance(o, dict):
            if isinstance(o.get(layer), dict):
                return o[layer]
            for v in o.values():
                if (hit := find(v)) is not None:
                    return hit
        elif isinstance(o, list):
            for v in o:
                if (hit := find(v)) is not None:
                    return hit
        return None

    return find(json.loads(raw))


def read_cog_window(url: str, bbox, factor: int = 1):
    """Range-read the bbox window of a remote COG -> (values float32 with NaN, lats ascending, lons)."""
    import numpy as np
    import rasterio
    from rasterio.windows import from_bounds

    env = {
        "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
        "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tiff,.tif",
        "GDAL_HTTP_MAX_RETRY": "3",
        "GDAL_HTTP_RETRY_DELAY": "5",
    }
    try:
        import certifi

        env["CURL_CA_BUNDLE"] = certifi.where()
    except ImportError:
        pass
    with rasterio.Env(**env), rasterio.open("/vsicurl/" + url) as src:
        t = src.transform
        if t.b != 0 or t.d != 0 or t.e >= 0:
            raise DataError(f"{url} is not a north-up lat/lon grid")
        if bbox is None:
            window = rasterio.windows.Window(0, 0, src.width, src.height)
        else:
            north, west, south, east = bbox
            window = from_bounds(west, south, east, north, t).round_offsets().round_lengths()
        if factor > 1:
            # decimated read: GDAL takes the COG overviews (cheap), averaging into factor x factor blocks
            from rasterio.enums import Resampling

            shape = (max(1, int(window.height) // factor), max(1, int(window.width) // factor))
            raw = src.read(
                1, window=window, out_shape=shape, resampling=Resampling.average, masked=True
            )
            values = raw.astype("float32").filled(np.nan)
            wt = src.window_transform(window) * rasterio.Affine.scale(
                window.width / shape[1], window.height / shape[0]
            )
        else:
            values = src.read(1, window=window, boundless=False).astype("float32")
            if src.nodata is not None:
                values[values == src.nodata] = np.nan
            wt = src.window_transform(window)
        lons = wt.c + wt.a * (np.arange(values.shape[1]) + 0.5)
        lats = wt.f + wt.e * (np.arange(values.shape[0]) + 0.5)
        units = (src.tags().get("units") or "").strip()
    return values[::-1], lats[::-1], lons, units


def fetch_usgs_layer(layer, start, end, bbox, factor=1):
    """Every granule of a USGS COG layer whose last day falls in start..end, as a Dataset.

    (By last day, so 10-day composites issued every 5 days are not picked twice.)
    """
    import numpy as np
    import pandas as pd
    import xarray as xr

    allg = layer_granules(layer)
    granules = [g for g in allg if start <= g[2] <= end]
    span = f"{allg[0][1]} to {allg[-1][2]}" if allg else "none"
    base, kind, rest = layer_base(layer)
    later = (
        f" {base}{LATEST}_{rest} adds the preliminary periods after the final layer's last one."
        if kind == "" and base in ("chirps", *PRELIM_BASES) and allg and allg[-1][2] < end
        else ""
    )
    if not granules:
        raise DataError(
            f"no {layer} granule ends within {start}..{end}; the layer covers {span}.{later}"
        )
    # a window the layer covers only in part stops here, rather than returning fewer periods
    first, last = granules[0], granules[-1]
    if first[1] > start:
        hint = (
            f" {base}{LATEST}_{rest} joins the final layer and the preliminary periods after it."
            if kind == PRELIM
            else ""
        )
        raise DataError(
            f"{layer} covers {span}, so {start}..{end} would start on {first[1]}: only part of the window.{hint}"
        )
    if (end - last[2]).days >= (last[2] - last[1]).days + 1:
        raise DataError(
            f"{layer} covers {span}, so {start}..{end} would end on {last[2]}: only part of the window.{later}"
        )
    prelim = [g for g in granules if g[3] == f"{base}{PRELIM}_{rest}" and kind == LATEST]
    print(
        f"USGS COG {layer}: {len(granules)} granule(s)"
        + (f", {len(prelim)} preliminary from {prelim[0][1]}" if prelim else ""),
        file=sys.stderr,
    )
    cubes, lats, lons, units = [], None, None, ""
    for name, _, _, folder in granules:
        values, la, lo, units = read_cog_window(f"{COG_BASE}/{folder}/{name}", bbox, factor)
        if lats is not None and values.shape != cubes[0].shape:
            raise DataError(f"{name} is on a different grid from the first granule.")
        cubes.append(values)
        lats, lons = la, lo
    stat = layer.rsplit("_", 1)[-1]
    # a -latest layer is named after its final layer
    product = (base if kind == LATEST else layer.split("_", 1)[0]).replace("-", "_")
    if product.startswith(("eviirsndvi", "emodisndvi", "evmod")):
        # NDVI COGs store bytes as the zips do: NDVI and anomaly (DN - 100) / 100, percent as DN; 0 and > 250 no data.
        for c in cubes:
            c[(c > 250) | (c <= 0)] = np.nan
            if stat in ("data", "anom"):
                c -= 100.0
                c /= 100.0
        units = "%" if stat in ("pctm", "pctn") else "1"
    var = f"{product}_{stat}"
    if product.startswith(("chirps", "rfe", "arc")) and stat in (
        "data",
        "anom",
        "mean",
        "zscore",
        "pctm",
    ):
        # rainfall is written as precip (the weather-skills naming rule), whatever the source calls it
        var = {
            "data": "precip",
            "anom": "precip_anomaly",
            "mean": "precip_mean",
            "zscore": "precip_zscore",
            "pctm": "precip_pct_of_mean",
        }[stat]
        units = units or {"zscore": "1", "pctm": "%"}.get(stat, "mm")
    times = pd.DatetimeIndex([g[1] for g in granules]).values.astype("datetime64[ns]")
    ends = pd.DatetimeIndex([g[2] + dt.timedelta(days=1) for g in granules]).values.astype(
        "datetime64[ns]"
    )
    if not units:
        units = {"pctm": "%", "pctn": "%", "zscore": "1"}.get(stat)
    if not units:
        # the portal config names each layer's units (it also says "deg C" for LST percent layers,
        # hence the statistic's own units first)
        portal_units = ((portal_layer_info(layer) or {}).get("units") or "").strip()
        units = {"deg C": "degC", "deg c": "degC", "C": "degC"}.get(
            portal_units, portal_units
        ) or None
    if not units:
        raise DataError(
            f"{layer} carries no units and its statistic {stat!r} does not tell them; "
            "add the layer to fews-net-fetch's unit table before using it."
        )
    ds = xr.Dataset(
        {
            var: (
                ("time", "latitude", "longitude"),
                np.stack(cubes),
                {"units": units, "long_name": f"USGS FEWS NET {layer}"},
            )
        },
        coords={
            "time": times,
            "latitude": lats,
            "longitude": lons,
            "time_bounds": (("time", "nv"), np.stack([times, ends], axis=1)),
        },
    )
    ds["time"].attrs.update(standard_name="time", axis="T", bounds="time_bounds")
    ds["latitude"].attrs.update(standard_name="latitude", units="degrees_north", axis="Y")
    ds["longitude"].attrs.update(standard_name="longitude", units="degrees_east", axis="X")
    ds.attrs.update(
        weather_skills_source="fews-net",
        title=f"USGS FEWS NET Data Portal layer {layer}",
        source_url=f"{COG_BASE}/{layer}/",
        usgs_layer=layer,
    )
    if kind == LATEST:
        final = [g for g in granules if g not in prelim]
        name = "CHIRPS" if base == "chirps" else base
        ds.attrs["comment"] = (
            f"Final {name} {final[0][1]} to {final[-1][2]}" if final else f"No final {name}"
        ) + (
            f"; preliminary {name} from {prelim[0][1]}." if prelim else "; no preliminary periods."
        )
        ds.attrs["preliminary_from"] = str(prelim[0][1]) if prelim else "none"
    return ds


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
    "--usgs-layer",
    help="Any USGS FEWS NET Data Portal COG layer (e.g. soilmoisture-0-100cm_global_month_pctm, "
    "eviirs-lst_global_dekad_anom), read for --start-time..--end-time and --bbox; ignores -v and --region.",
)
@weather_skill.argument(
    "--graphic",
    action="store_true",
    help="Write USGS's published map PNG for the first -v layer instead of data: the dekad holding "
    "--end-time (default: the latest). -o must end in .png.",
)
@weather_skill.argument(
    "--pentadal",
    action="store_true",
    help="NDVI with --graphic: the eVIIRS 10-day composites issued every 5 days (periods 1-72, "
    "anomaly against 2012-2021) that FEWS NET reports use, instead of the calendar dekads.",
)
@weather_skill.argument(
    "--usgs-graphic",
    help="Any published USGS FEWS NET map family from the bundled catalog (chirps-seasonal, soil-moisture, "
    "ndvi-pentadal, wrsi, rfe-dekadal, eta-seasonal, ...): the newest map ending on or before --end-time "
    "(default: the newest). Needs --geo and the family's --opt values; see --list-graphics.",
)
@weather_skill.argument(
    "--geo",
    help="--usgs-graphic: where, as a short name (southern, east, west, north, africa, afghanistan, yemen, "
    "centralamerica, haiti, ...) or a path under the USGS web folder (asia/middleeast/yemen).",
)
@weather_skill.argument(
    "--opt",
    action="append",
    help="--usgs-graphic option NAME=VALUE, repeatable (e.g. stat=anomaly, season=octmay, depth=0_10cm, "
    "run=southern, layer=sos_anomaly). An option with one value for the --geo is filled in.",
)
@weather_skill.argument(
    "--list-graphics",
    action="store_true",
    probe=True,
    help="List the USGS map families; with --usgs-graphic, where it exists and its option values "
    "(narrowed by --geo); then exit.",
)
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
    graphic=False,
    pentadal=False,
    usgs_layer=None,
    usgs_graphic=None,
    geo=None,
    opt=None,
    list_graphics=False,
    output=None,
    **kwargs,
):
    """Fetch FEWS NET dekadal crop water (WRSI) or eVIIRS NDVI grids for a date range as a weather-skills Zarr."""
    import numpy as np
    import pandas as pd
    import xarray as xr

    if list_graphics:
        list_graphics_fn(usgs_graphic, geo)
        return None
    if usgs_graphic:
        if output is None or not str(output).lower().endswith(".png"):
            raise UsageError("--usgs-graphic writes a PNG: pass -o NAME.png.")
        return fetch_usgs_graphic(usgs_graphic, geo, opt, end_time, output)

    if usgs_layer:
        if start_time is None or end_time is None:
            raise UsageError("--usgs-layer needs --start-time and --end-time.")
        if bbox is None:
            print("WARNING: no --bbox; reading whole global granules.", file=sys.stderr)
        return fetch_usgs_layer(usgs_layer, start_time, end_time, bbox, coarsen)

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

    if pentadal and not (graphic and product == "ndvi"):
        raise UsageError("--pentadal applies to NDVI layers with --graphic only.")
    if graphic:
        if output is None or not str(output).lower().endswith(".png"):
            raise UsageError("--graphic writes a PNG: pass -o NAME.png.")
        return fetch_graphic(product, region, season, variables[0], end_time, pentadal, output)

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
