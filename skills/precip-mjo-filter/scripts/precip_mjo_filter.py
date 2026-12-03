# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.1.1",
#   "cftime>=1.6",
#   "dynamical-catalog==1.0.1",
#   "icechunk",
#   "netcdf4",
#   "numpy",
#   "pandas",
#   "scipy",
#   "xarray",
#   "zarr",
# ]
# ///
"""Filter an ensemble precipitation forecast into its MJO signal (padded wavenumber-frequency)."""

from __future__ import annotations

import sys
from pathlib import Path

from weather_skills_core import DataError, Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

# Source-to-output transform declaration
# - Forecast precipitation (any rate: kg m-2 s-1, mm day-1, mm h-1, m s-1) and IMERG Late
#   (kg m-2 s-1, half-hourly, 0.1 deg) are both converted to mm day-1
#   (1 kg m-2 = 1 mm of water); every output field is in mm day-1.
# - The forecast's steps (any length; step = interval start) are averaged into whole UTC
#   days, and any regular global grid is area-averaged onto the 1.5 deg grid.
# - IMERG Late is averaged to daily means (the 48 half-hours starting 00 UTC) and
#   area-averaged onto the 1.5 deg grid (exact cell-overlap weights). Those daily fields are
#   read from the yearly archive (imerg_late_<YYYY>.nc, `precip` in mm day-1) when it holds
#   them, and from dynamical.org otherwise.
# - Output names: precip_anomaly, precip_mjo, precip_mjo_obs_only, precip_mjo_local_std_a/b,
#   precip_mjo_clim_amp_p90/p99/p90_all.

IMERG_DATASET = "nasa-imerg-analysis-late"
IMERG_VAR = "precipitation_surface"
IMERG_EPOCH = "1998-01-01"  # the store's first half-hour; its shards hold 30 days
BLOCK_DAYS = 30
STEPS_PER_DAY = 48
CACHE_DIR = Path.home() / ".cache" / "chc-skills" / "imerg"
GRID_LAT_MAX = 15.0  # cached band: 15S-15N on the 1.5 degree grid
GRID_RES = 1.5
PRECIP_NAMES = (
    "precipitation_surface",
    "average_precipitation_rate_surface",
    "pr",
    "tp",
    "precip",
    "total_precipitation_24hr",
)
# Daily 1.5 degree IMERG Late, 15S-15N, one netCDF per year (what _read_block writes).
OBS_SOURCE = "https://storage.googleapis.com/africa-forecasting-data/imerg"
ARCHIVE_NAME = "imerg_late_{year}.nc"
ARCHIVE_VAR = "precip"

N_HARMONICS = 4
BETA_LAT = 15
MAX_LEAD_SMOOTHING = 7
SERIES_DAYS = 1461
TAPER_DAYS = 365
AMP_LAT = 5
STD_HALF_WINDOW = 60
REFORECAST_YEARS = range(2006, 2025)
MIN_BIAS_YEARS = 5
MAX_NAN_FRACTION = 0.01
SHORT_FORECAST_DAYS = 20  # below this the zeros after the forecast distort its filtered days
MEMBER_BATCH_CELLS = 48

# Janiga et al. (2018) MJO band: eastward zonal wavenumber 0..9, period 20..100 days,
# after a 100-day running-mean high-pass.
MJO = {"label": "MJO", "k": (0, 9), "period": (20, 100), "highpass": 100}
# MJO check: a stricter band, and the windows and regions the check values are reported for.
TIGHT_BAND = "1-5/30-96"
CHECK_OBS_DAYS = 90  # observed days before the forecast the "observed" values use
CHECK_LON_HALF = 15  # the windowed values are smoothed over +-15 degrees of longitude
CHECK_RUN_DAYS = 31  # running window of the time-resolved net eastward variance
CHECK_NORMAL_HALF = 7  # its calendar-day normal is smoothed over +-7 days
CHECK_BATCH = 25  # members per FFT batch for the check bands
CHECK_REGIONS = {
    "Africa": (20, 50),
    "Indian Ocean": (60, 90),
    "Maritime Continent": (100, 140),
    "West Pacific": (140, 180),
}

# Units of a daily-mean precipitation rate -> factor to mm day-1 (spaces, ^ and ** removed).
RATE_FACTORS = {
    "kgm-2s-1": 86400.0,
    "kg/m2/s": 86400.0,
    "mms-1": 86400.0,
    "mm/s": 86400.0,
    "kgm-2day-1": 1.0,
    "kgm-2d-1": 1.0,
    "mmday-1": 1.0,
    "mmd-1": 1.0,
    "mm/day": 1.0,
    "mm/d": 1.0,
    "mmh-1": 24.0,
    "mmhr-1": 24.0,
    "mm/h": 24.0,
    "mm/hr": 24.0,
    "ms-1": 86400.0e3,
    "m/s": 86400.0e3,
}
TOTAL_UNITS = {"mm", "m", "kgm-2", "kg/m2"}


def _norm_units(units):
    return str(units).replace(" ", "").replace("**", "").replace("^", "")


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------


def _pick_dim(ds, preferred):
    from weather_skills_core.standard_dataset import names_for

    return next((n for n in names_for(preferred) if n in ds.dims), None)


def _cell_edges(x):
    """Edges of the cells centred on coordinates x (monotonic, either direction)."""
    import numpy as np

    x = np.asarray(x, dtype=float)
    mid = (x[1:] + x[:-1]) / 2
    return np.concatenate([[2 * x[0] - mid[0]], mid, [2 * x[-1] - mid[-1]]])


def _horizontal_weights(src_lat, src_lon, lat_max):
    """Area weights from the forecast grid onto the 1.5 degree grid.

    Returns (grid lats kept, grid lons, lat weights (lat, src_lat), lon weights (lon, src_lon),
    exact), where exact means the forecast already is the 1.5 degree grid. A grid latitude is
    kept when |lat| <= lat_max and the forecast covers its whole cell."""
    import numpy as np

    lats, lons = _grid()
    if len(src_lat) < 2:
        raise UsageError("the forecast needs more than one latitude")
    lat_width = np.abs(np.diff(np.clip(_cell_edges(src_lat), -90, 90)))
    wl = _overlap_weights(lats, src_lat, lat_width, wrap=False)
    keep = (np.abs(lats) <= lat_max + 1e-6) & (wl.sum(axis=1) >= GRID_RES * 0.999)
    if not keep[np.abs(lats) <= AMP_LAT + 1e-6].all():
        raise UsageError(
            f"the forecast must cover {AMP_LAT}S-{AMP_LAT}N within --lat-max {lat_max:g}; "
            f"it covers latitudes {np.min(src_lat):g}..{np.max(src_lat):g}"
        )
    wl = wl[keep] * np.cos(np.deg2rad(src_lat))[None, :]
    wl /= wl.sum(axis=1, keepdims=True)
    wo = _overlap_weights(lons, src_lon, 360.0 / len(src_lon), wrap=True)
    wo /= wo.sum(axis=1, keepdims=True)
    exact = all(((w > 1e-9).sum(axis=1) == 1).all() for w in (wl, wo))
    return lats[keep], lons, wl, wo, exact


def _daily_weights(init, steps, ends):
    """(days, weights (day, step)): each step's share of every whole UTC day it covers.

    Step s covers [init + s, init + end), labelled at the interval start as dynamical-fetch
    writes. The days are the consecutive UTC days the forecast covers completely, from the
    first midnight on or after the first step."""
    import numpy as np
    import pandas as pd

    t0 = (init + steps).values.astype("datetime64[s]").astype(np.int64)
    t1 = (init + ends).values.astype("datetime64[s]").astype(np.int64)
    first = pd.Timestamp(init + steps[0]).ceil("D")
    last = pd.Timestamp(init + ends[-1]).floor("D")
    days = pd.date_range(first, last - pd.Timedelta(days=1), freq="D")
    d0 = days.values.astype("datetime64[s]").astype(np.int64)[:, None]
    overlap = np.clip(np.minimum(t1[None], d0 + 86400) - np.maximum(t0[None], d0), 0, None)
    weights = overlap / 86400.0
    full = weights.sum(axis=1) >= 0.999
    n = len(days) if full.all() else int(np.argmin(full))
    if n < len(days):
        print(
            f"WARNING: the forecast steps leave a gap on {days[n]:%Y-%m-%d}; "
            f"using the {n} whole days before it",
            file=sys.stderr,
        )
    return days[:n], weights[:n]


def _forecast_precip(ds, variable, lat_max):
    """Input forecast -> (precip mm day-1 (number, day, lat, lon) on the 1.5 degree grid,
    members, init, first forecast day, lats, lons, a note on the regridding)."""
    import numpy as np
    import pandas as pd
    from weather_skills_core.standard_dataset import detect_spatial_dims
    from weather_skills_core.standard_utils import ensure_normalized_longitude

    if variable is None:
        variable = next((n for n in PRECIP_NAMES if n in ds.data_vars), None)
        if variable is None:
            if len(ds.data_vars) != 1:
                raise UsageError(
                    f"pass -v: no precipitation variable ({', '.join(PRECIP_NAMES)}) in the "
                    f"input; available: {', '.join(ds.data_vars)}"
                )
            variable = next(iter(ds.data_vars))
    if variable not in ds.data_vars:
        raise UsageError(
            f"variable {variable!r} not in input; available: {', '.join(ds.data_vars)}"
        )
    raw_units = ds[variable].attrs.get("units", "")
    units = _norm_units(raw_units)
    if units in TOTAL_UNITS:
        raise UsageError(
            f"{variable} has units {raw_units!r}, an accumulated total; a precipitation rate is "
            "needed (run deaccumulate, or divide totals by their period, first)"
        )
    if units not in RATE_FACTORS:
        raise UsageError(
            f"{variable} has units {raw_units!r}; a precipitation rate is needed "
            "(kg m-2 s-1, mm day-1, mm h-1 or m s-1)"
        )
    factor = RATE_FACTORS[units]

    lat_dim, lon_dim = detect_spatial_dims(ds)
    step_dim = _pick_dim(ds, "prediction_timedelta")
    if step_dim is None or "time" not in ds.coords or ds["time"].ndim != 0:
        raise UsageError(
            "input must be one forecast: a scalar `time` init plus a `step` lead dim "
            "(as dynamical-fetch / ecmwf-fetch write)"
        )
    steps = pd.to_timedelta(ds[step_dim].values)
    if len(steps) < 1 or not (np.diff(steps.values) > np.timedelta64(0, "ns")).all():
        raise UsageError(f"the forecast's {step_dim} must be increasing")
    bounds_name = ds[step_dim].attrs.get("bounds")
    if bounds_name in ds.variables:
        ends = pd.to_timedelta(ds[bounds_name].values[:, 1])
    elif len(steps) >= 2:
        gaps = np.diff(steps.values)
        ends = pd.to_timedelta(steps.values + np.append(gaps, gaps[-1]))
    else:
        raise UsageError("the forecast needs at least two steps")

    da = ds[variable].rename({lat_dim: "latitude", lon_dim: "longitude", step_dim: "step"})
    member_dim = _pick_dim(da.to_dataset(), "member")
    if member_dim is None:
        da = da.expand_dims(number=[0])
    elif member_dim != "number":
        da = da.rename({member_dim: "number"})
    da = ensure_normalized_longitude(da, "longitude").sortby("longitude")
    extra = [d for d in da.dims if d not in ("number", "step", "latitude", "longitude")]
    if extra:
        raise UsageError(f"{variable} has extra dims {extra}; select them away first")

    lon = da.longitude.values
    spacing = np.diff(lon)
    if len(lon) < 2 or np.ptp(spacing) > 1e-3 or abs(len(lon) * spacing[0] - 360) > 1e-3:
        raise UsageError(
            "the wavenumber-frequency filter needs every longitude on an evenly spaced grid; "
            "re-fetch the forecast with --bbox 30/-180/-30/180 (or no --bbox)"
        )
    # Only the rows that can reach a kept 1.5 degree cell are read.
    rows = np.flatnonzero(np.abs(da.latitude.values) <= lat_max + GRID_RES)
    if len(rows) < 2:
        raise UsageError(f"the forecast has no latitudes within {lat_max:g} degrees")
    da = da.isel(latitude=rows)
    lats, lons, wl, wo, exact = _horizontal_weights(da.latitude.values, lon, lat_max)
    if exact:
        grid_note = "input on the 1.5 degree grid"
    else:
        grid_note = f"area-averaged from a {spacing[0]:g} degree grid onto 1.5 degrees"
        print(f"Regridding the forecast: {grid_note}", file=sys.stderr)

    init = pd.Timestamp(ds["time"].values)
    days, wt = _daily_weights(init, steps, ends)
    if len(days) < 2:
        raise UsageError(f"the forecast covers {len(days)} whole UTC days; at least 2 are needed")
    used = np.flatnonzero(wt.sum(axis=0) > 0)
    wt = wt[:, used]
    hours = sorted({round(float(h), 3) for h in ((ends - steps) / pd.Timedelta(hours=1))[used]})
    if hours != [24.0] or init != init.normalize():
        print(
            f"Averaging {'/'.join(f'{h:g}' for h in hours)}-hourly steps of the "
            f"{init:%Y-%m-%d %H} UTC init into UTC days {days[0]:%Y-%m-%d}..{days[-1]:%Y-%m-%d}",
            file=sys.stderr,
        )

    da = da.isel(step=used).transpose("number", "step", "latitude", "longitude")
    out = np.empty((da.sizes["number"], len(days), len(lats), len(lons)))
    for m in range(da.sizes["number"]):
        x = np.asarray(da.isel(number=m).values, dtype=np.float64)
        if np.isnan(x).any():
            raise DataError(
                "the forecast has missing values (init still publishing?); use the previous init"
            )
        x = np.einsum("sij,ai,bj->sab", x, wl, wo, optimize=True)
        out[m] = np.tensordot(wt, x, axes=([1], [0])) * factor
    return out, da.number.values, init, days[0], lats, lons, grid_note


def _grid_index(target, grid, what):
    """Indices of `target` coordinates in `grid` (exact to 0.01 deg) or exit 1."""
    import numpy as np

    idx = np.abs(np.asarray(target)[:, None] - np.asarray(grid)[None, :]).argmin(axis=1)
    if np.abs(np.asarray(grid)[idx] - target).max() > 0.01:
        raise DataError(f"{what} is not on the 1.5 degree grid")
    return idx


# ---------------------------------------------------------------------------
# Observations: IMERG Late (dynamical.org) -> daily 1.5 degree, cached per 30-day block
# ---------------------------------------------------------------------------


def _grid():
    """The cached 1.5 degree grid: latitudes -15..15 ascending, longitudes -180..178.5."""
    import numpy as np

    n_lat = round(2 * GRID_LAT_MAX / GRID_RES) + 1
    lats = np.linspace(-GRID_LAT_MAX, GRID_LAT_MAX, n_lat)
    lons = np.arange(-180.0, 180.0, GRID_RES)
    return lats, lons


def _overlap_weights(target, source, src_width, wrap):
    """(len(target), len(source)) overlap of 1.5 degree target cells with source cells."""
    import numpy as np

    d = np.asarray(source)[None, :] - np.asarray(target)[:, None]
    if wrap:
        d = (d + 180.0) % 360.0 - 180.0
    half = GRID_RES / 2
    lo = np.maximum(d - src_width / 2, -half)
    hi = np.minimum(d + src_width / 2, half)
    return np.clip(hi - lo, 0.0, None)


def _imerg_store():
    """(IMERG Late precipitation DataArray, last day with all 48 half-hours)."""
    import dynamical_catalog
    import pandas as pd

    try:
        da = dynamical_catalog.open(IMERG_DATASET, chunks=None)[IMERG_VAR]
    except Exception as exc:
        raise DataError(
            f"could not open {IMERG_DATASET} on dynamical.org ({exc}); check the network and retry"
        ) from exc
    last = pd.Timestamp(da.time.values[-1])
    last_day = (last + pd.Timedelta(minutes=30)).normalize() - pd.Timedelta(days=1)
    return da, last_day


def _block_start(b):
    import pandas as pd

    return pd.Timestamp(IMERG_EPOCH) + pd.Timedelta(days=BLOCK_DAYS * b)


def _block_of(day):
    import pandas as pd

    return (pd.Timestamp(day) - pd.Timestamp(IMERG_EPOCH)).days // BLOCK_DAYS


def _read_block(da, b, n_days, workers):
    """Daily-mean IMERG (n_days, lat, lon) in mm day-1 on the cached grid, for the first
    n_days of block b. Read in shard-sized pieces in parallel to bound memory."""
    from concurrent.futures import ThreadPoolExecutor

    import numpy as np
    import pandas as pd
    from weather_skills_core.standard_utils import is_transient

    lats, lons = _grid()
    src_lat, src_lon = da.latitude.values, da.longitude.values
    w_lat = _overlap_weights(lats, src_lat, 0.1, wrap=False) * np.cos(np.deg2rad(src_lat))
    w_lon = _overlap_weights(lons, src_lon, 0.1, wrap=True)
    rows = np.flatnonzero(w_lat.sum(axis=0) > 0)
    start = _block_start(b)
    times = da.get_index("time")
    t0 = times.get_loc(start)
    n_steps = n_days * STEPS_PER_DAY
    if times[t0 + n_steps - 1] != start + pd.Timedelta(minutes=30) * (n_steps - 1):
        raise DataError(f"{IMERG_DATASET} has gaps in its time axis after {start:%Y-%m-%d}")
    pieces = [
        (r0, min(r0 + 100 - r0 % 100, rows[-1] + 1), c0, min(c0 + 900, len(src_lon)))
        for r0 in sorted({rows[0], *range((rows[0] // 100 + 1) * 100, rows[-1] + 1, 100)})
        for c0 in range(0, len(src_lon), 900)
    ]

    def piece(p):
        r0, r1, c0, c1 = p
        for attempt in range(3):
            try:
                x = da.isel(
                    time=slice(t0, t0 + n_steps), latitude=slice(r0, r1), longitude=slice(c0, c1)
                ).values
                break
            except Exception as exc:
                if attempt == 2 or not is_transient(exc):
                    raise DataError(
                        f"could not read {IMERG_DATASET} for {start:%Y-%m-%d} ({exc}); retry"
                    ) from exc
        x = x.reshape(n_days, STEPS_PER_DAY, r1 - r0, c1 - c0)
        count = np.isfinite(x).sum(axis=1)
        daily = np.nansum(x, axis=1, dtype=np.float64) / np.maximum(count, 1)
        del x
        ok = (count >= 40).astype(np.float64)
        daily = np.where(ok > 0, daily, 0.0)
        wl, wo = w_lat[:, r0:r1], w_lon[:, c0:c1]
        num = np.einsum("tij,ai,bj->tab", daily, wl, wo, optimize=True)
        den = np.einsum("tij,ai,bj->tab", ok, wl, wo, optimize=True)
        return num, den

    num = np.zeros((n_days, len(lats), len(lons)))
    den = np.zeros_like(num)
    with ThreadPoolExecutor(workers) as ex:
        for n, d in ex.map(piece, pieces):
            num += n
            den += d
    full = np.einsum("ai,bj->ab", w_lat[:, rows], w_lon)[None]
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.where(den >= 0.5 * full, num / den, np.nan)
    return (out * 86400.0).astype(np.float32)  # kg m-2 s-1 -> mm day-1


def _archive_file(source, year, cache_dir):
    """Local path of the archive's file for one year, or None when the archive lacks it.

    From a folder the file is used in place. From a URL it is downloaded into the cache; a
    whole year is kept, a partial one (the current year) is downloaded again on every run."""
    import time
    import urllib.error
    import urllib.request

    import pandas as pd
    import xarray as xr

    name = ARCHIVE_NAME.format(year=year)
    if "://" not in source:
        path = Path(source) / name
        return path if path.is_file() else None
    local = Path(cache_dir) / "archive" / name
    if local.is_file():
        try:
            with xr.open_dataset(local, engine="netcdf4") as f:
                complete = pd.Timestamp(f.time.values[-1]) >= pd.Timestamp(f"{year}-12-31")
        except Exception:  # noqa: BLE001 - a truncated download fails in many ways; re-fetch it
            complete = False
        if complete:
            return local
    url = f"{source.rstrip('/')}/{name}"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                body = r.read()
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            err = exc
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            err = exc
        time.sleep(2 * (attempt + 1))
    else:
        if local.is_file():
            print(f"WARNING: could not refresh {url} ({err}); using {local}", file=sys.stderr)
            return local
        raise DataError(
            f"could not download {url} ({err}); check the network, or pass --obs-source "
            "dynamical to read IMERG from dynamical.org only"
        )
    local.parent.mkdir(parents=True, exist_ok=True)
    tmp = local.with_suffix(".tmp")
    tmp.write_bytes(body)
    tmp.replace(local)
    return local


def _read_archive(source, start, end, cache_dir):
    """Yearly archive files covering start..end -> list of (time, lat, lon) DataArrays."""
    import numpy as np
    import xarray as xr

    lats, lons = _grid()
    parts = []
    for year in range(start.year, end.year + 1):
        path = _archive_file(source, year, cache_dir)
        if path is None:
            continue
        with xr.open_dataset(path, engine="netcdf4") as f:
            da = f[ARCHIVE_VAR].load()
        if da.attrs.get("units") != "mm day-1":
            raise DataError(f"{path} has {ARCHIVE_VAR} in {da.attrs.get('units')!r}, not mm day-1")
        if not (
            da.latitude.size == lats.size
            and np.allclose(da.latitude.values, lats)
            and da.longitude.size == lons.size
            and np.allclose(da.longitude.values, lons)
        ):
            raise DataError(f"{path} is not on the 15S-15N 1.5 degree grid of the IMERG cache")
        parts.append(da.transpose("time", "latitude", "longitude").sel(time=slice(start, end)))
    return parts


def _cached_block(cache_dir, tag, first):
    """A cached block (complete, else the longest partial one) or None."""
    import numpy as np

    path = cache_dir / f"{tag}_{first:%Y%m%d}.npy"
    if path.is_file():
        return np.load(path)
    partial = sorted(
        cache_dir.glob(f"{tag}_{first:%Y%m%d}_*d.npy"),
        key=lambda p: int(p.stem.rsplit("_", 1)[1][:-1]),
    )
    return np.load(partial[-1]) if partial else None


def _read_dynamical(days, cache_dir, workers):
    """IMERG from dynamical.org for the blocks holding `days` -> (time, lat, lon) DataArrays.

    Each 30-day block is cached: whole blocks once, a partial block (the newest) under its
    day count, and read again only when a later day is needed."""
    import numpy as np
    import pandas as pd
    import xarray as xr

    cache_dir.mkdir(parents=True, exist_ok=True)
    tag = f"{IMERG_DATASET}_1p5deg_{int(GRID_LAT_MAX)}S{int(GRID_LAT_MAX)}N"
    lats, lons = _grid()
    blocks = sorted({_block_of(d) for d in days})
    store = None
    parts = []
    for i, b in enumerate(blocks):
        first = _block_start(b)
        need = min(first + pd.Timedelta(days=BLOCK_DAYS - 1), days.max())
        x = _cached_block(cache_dir, tag, first)
        if x is None or first + pd.Timedelta(days=len(x) - 1) < need:
            if store is None:
                store = _imerg_store()
            da, last_day = store
            n_days = min(BLOCK_DAYS, (last_day - first).days + 1)
            if n_days < 1:
                break
            print(
                f"  IMERG block {first:%Y-%m-%d} ({i + 1}/{len(blocks)}, {n_days} days)...",
                file=sys.stderr,
                flush=True,
            )
            x = _read_block(da, b, n_days, workers)
            name = f"{tag}_{first:%Y%m%d}" + ("" if n_days == BLOCK_DAYS else f"_{n_days}d")
            tmp = cache_dir / f"{name}.tmp.npy"
            np.save(tmp, x)
            tmp.replace(cache_dir / f"{name}.npy")
            for old in cache_dir.glob(f"{tag}_{first:%Y%m%d}_*d.npy"):
                if old.stem != name:
                    old.unlink()
        times = pd.date_range(first, periods=len(x), freq="D")
        parts.append(
            xr.DataArray(
                x,
                dims=("time", "latitude", "longitude"),
                coords={"time": times, "latitude": lats, "longitude": lons},
            )
        )
    return parts


def _read_obs(start, end, source, cache_dir, workers):
    """IMERG daily precipitation (time, latitude, longitude) in mm day-1, start..end (or up to
    the last day available): the archive at `source` first, dynamical.org for the rest."""
    import numpy as np
    import pandas as pd
    import xarray as xr

    cache_dir = Path(cache_dir)
    lats, lons = _grid()
    days = pd.date_range(start, end, freq="D")
    values = np.full((len(days), len(lats), len(lons)), np.nan, np.float32)
    have = np.zeros(len(days), bool)

    def put(parts):
        for da in parts:
            idx = days.get_indexer(da.get_index("time"))
            ok = idx >= 0
            values[idx[ok]] = da.values[ok]
            have[idx[ok]] = True

    if source != "dynamical":
        put(_read_archive(source, start, end, cache_dir))
        if have.any():
            got = days[have]
            print(f"  archive {source}: {got[0]:%Y-%m-%d}..{got[-1]:%Y-%m-%d}", file=sys.stderr)
    missing = days[~have]
    if len(missing):
        print(
            f"  {len(missing)} days ({missing[0]:%Y-%m-%d}..{missing[-1]:%Y-%m-%d}) from "
            f"{IMERG_DATASET} on dynamical.org",
            file=sys.stderr,
        )
        put(_read_dynamical(missing, cache_dir, workers))
    n = int(np.flatnonzero(have).max()) + 1 if have.any() else 0
    return xr.DataArray(
        values[:n],
        dims=("time", "latitude", "longitude"),
        coords={"time": days[:n], "latitude": lats, "longitude": lons},
    )


def _fill_gaps(obs, what):
    """Interpolate NaN days in time; exit 1 when more than MAX_NAN_FRACTION are missing."""
    import numpy as np

    bad = np.isnan(obs.values).any(axis=(1, 2))
    if not bad.any():
        return obs
    if bad.mean() > MAX_NAN_FRACTION:
        raise DataError(
            f"IMERG has missing cells on {int(bad.sum())} of {len(bad)} days of {what}; "
            "pick other --clim-years"
        )
    print(f"  {int(bad.sum())} IMERG days with missing cells interpolated in time", file=sys.stderr)
    return obs.interpolate_na("time", method="linear").ffill("time").bfill("time")


# ---------------------------------------------------------------------------
# Anomalies: annual cycle and (optional) lead-dependent reforecast bias
# ---------------------------------------------------------------------------


def _harmonics(times):
    import numpy as np
    import pandas as pd

    days = (pd.DatetimeIndex(times) - pd.Timestamp("2000-01-01")).days.values
    phase = 2 * np.pi * days / 365.25
    cols = [np.ones_like(phase, dtype=float)]
    for k in range(1, N_HARMONICS + 1):
        cols += [np.cos(k * phase), np.sin(k * phase)]
    return np.column_stack(cols)


def _fit_annual_cycle(obs, clim_years):
    """Mean + N_HARMONICS harmonics of obs (time, ...) over clim_years -> times -> cycle."""
    import numpy as np

    fit = obs.sel(time=slice(str(clim_years[0]), str(clim_years[1])))
    if fit.sizes["time"] < 365 * 3:
        raise DataError(
            f"only {fit.sizes['time']} IMERG days in {clim_years[0]}-{clim_years[1]} "
            "for the annual cycle"
        )
    shape = fit.shape[1:]
    coef, *_ = np.linalg.lstsq(
        _harmonics(fit.time.values),
        fit.values.reshape(fit.sizes["time"], -1).astype(np.float64),
        rcond=None,
    )
    return lambda times: (_harmonics(times) @ coef).reshape(len(times), *shape)


def _open_planette(group):
    import icechunk
    import xarray as xr

    try:
        storage = icechunk.s3_storage(
            bucket="planette-ifs-46-day", prefix="reforecasts", region="us-east-2", anonymous=True
        )
        store = icechunk.Repository.open(storage).readonly_session("main").store
        ds = xr.open_zarr(
            store,
            group=f"{group}/1p5latx1p5lon",
            consolidated=False,
            chunks=None,
            decode_timedelta=True,
        )
    except Exception as exc:
        raise DataError(
            f"could not open the Planette reforecast store ({exc}); retry or drop --bias-correct"
        ) from exc
    return ds.rename({"lead": "step", "lat": "latitude", "lon": "longitude"})


def _reforecast_inits(inits, init):
    import numpy as np
    import pandas as pd

    day = min(init.day, 28) if init.month == 2 else init.day
    picks = []
    for year in REFORECAST_YEARS:
        target = pd.Timestamp(year=year, month=init.month, day=day)
        i = int(np.argmin(np.abs((inits - target).days)))
        if abs((inits[i] - target).days) <= 4 and i not in picks:
            picks.append(i)
    if len(picks) < 10:
        raise DataError(f"only {len(picks)} reforecast years found near {init:%m-%d}")
    return picks


def _planette_precip(init, n_steps, lats, lons):
    """Planette ECMWF reforecast precipitation (mm day-1) near init's calendar day:
    ensemble mean (init_time, step, latitude, longitude)."""
    import pandas as pd

    da = _open_planette("single")["pr"]
    if _norm_units(da.attrs.get("units", "")) != "kgm-2s-1":
        raise DataError(f"Planette pr has units {da.attrs.get('units')!r}, not kg m-2 s-1")
    da = da.isel(init_time=_reforecast_inits(da.get_index("init_time"), init))
    da = da.isel(step=slice(0, n_steps))
    print(f"Reading Planette reforecasts ({da.sizes['init_time']} inits)...", file=sys.stderr)
    da = da.isel(
        latitude=_grid_index(lats, da.latitude.values, "the Planette reforecasts"),
        longitude=_grid_index(lons, ((da.longitude.values + 180) % 360) - 180, "Planette"),
    )
    da = (da.mean("number") * 86400.0).load()
    return da.assign_coords(step=pd.to_timedelta(da.step.values), latitude=lats, longitude=lons)


def _smooth_over_leads(x):
    import numpy as np

    out = np.empty_like(x)
    n = x.shape[0]
    for s in range(n):
        h = min(MAX_LEAD_SMOOTHING, s // 2)
        out[s] = x[max(0, s - h) : min(n, s + h + 1)].mean(axis=0)
    return out


def _lead_bias(rf, obs, annual_cycle, lats):
    """Lead-dependent model bias (step, lat, lon): per lead, the mean over reforecast years
    with IMERG of (rf_anom - beta * obs_anom), beta fitted over 15S-15N, smoothed over leads."""
    import numpy as np
    import pandas as pd

    steps = pd.to_timedelta(rf.step.values)
    have = obs.get_index("time")
    rf_anom, obs_anom = [], []
    for init in rf.init_time.values:
        valid = pd.Timestamp(init).normalize() + steps
        if not valid.isin(have).all():
            continue
        ac = annual_cycle(valid)
        rf_anom.append(rf.sel(init_time=init).values - ac)
        obs_anom.append(obs.sel(time=valid).values - ac)
    if len(rf_anom) < MIN_BIAS_YEARS:
        raise DataError(
            f"only {len(rf_anom)} reforecast years (2006-2024) fall in the IMERG period read; "
            f"widen --clim-years to cover at least {MIN_BIAS_YEARS}"
        )
    r, o = np.array(rf_anom), np.array(obs_anom)
    w = np.where(np.abs(lats) <= BETA_LAT, np.cos(np.deg2rad(lats)), 0.0)[None, None, :, None]
    beta = (w * r * o).sum(axis=(0, 2, 3)) / (w * o**2).sum(axis=(0, 2, 3))
    bias = _smooth_over_leads((r - beta[None, :, None, None] * o).mean(axis=0))
    print(
        f"Lead bias from {len(rf_anom)} reforecast years; beta day 1 {beta[0]:.2f}, "
        f"day {len(beta)} {beta[-1]:.2f}; mean bias {bias.mean():+.2f} mm day-1",
        file=sys.stderr,
    )
    return bias


# ---------------------------------------------------------------------------
# Wavenumber-frequency filtering (Janiga et al. 2018 padded method), MJO band
# ---------------------------------------------------------------------------


def _highpass(x, n_valid, window):
    import numpy as np

    v = x[:n_valid]
    c = np.concatenate([np.zeros((1,) + v.shape[1:]), np.cumsum(v, axis=0)])
    i = np.arange(n_valid)
    lo = np.clip(i - window // 2, 0, n_valid)
    hi = np.clip(i + window // 2 + 1, 0, n_valid)
    mean = (c[hi] - c[lo]) / (hi - lo).reshape((-1,) + (1,) * (v.ndim - 1))
    out = np.zeros_like(x)
    out[:n_valid] = v - mean
    return out


def _taper(x):
    import numpy as np

    w = np.ones(x.shape[0])
    w[:TAPER_DAYS] = 0.5 * (1 - np.cos(np.pi * np.arange(TAPER_DAYS) / TAPER_DAYS))
    return x * w.reshape((-1,) + (1,) * (x.ndim - 1))


def _band_mask(n_time, n_lon, band):
    """Boolean (frequency, wavenumber) mask; eastward wavenumber is -m * sign(f)."""
    import numpy as np

    f = np.fft.fftfreq(n_time)[:, None]
    m = np.fft.fftfreq(n_lon, 1 / n_lon)[None, :]
    k_east = -m * np.sign(f)
    k, period = band["k"], band["period"]
    return (
        (np.abs(f) >= 1 / period[1])
        & (np.abs(f) <= 1 / period[0])
        & (k_east >= k[0])
        & (k_east <= k[1])
    )


def _filter(series, n_valid, keep, bands=None):
    """series (time, ..., lon), non-zero for the first n_valid days -> MJO-filtered[keep].
    With `bands` (a list of band dicts), one filtered array per band from one FFT."""
    import numpy as np
    import scipy.fft

    n_time, n_lon = series.shape[0], series.shape[-1]
    shape = (n_time,) + (1,) * (series.ndim - 2) + (n_lon,)
    pre = _taper(_highpass(series, n_valid, MJO["highpass"]))
    spectrum = scipy.fft.fft2(pre, axes=(0, -1), workers=-1)
    out = []
    for band in bands or [MJO]:
        mask = _band_mask(n_time, n_lon, band).reshape(shape)
        x = scipy.fft.ifft2(spectrum * mask, axes=(0, -1), workers=-1).real[keep]
        out.append(x.astype(np.float32))
    return out if bands else out[0]


def _check_bands(tight):
    """The bands behind the MJO check: the MJO band, the tight band, the MJO band's westward
    mirror, and its k = 0 part. (The MJO band minus its zonal mean is its eastward k 1-9 part.)"""
    k1, period = MJO["k"][1], MJO["period"]
    return {
        "mjo": MJO,
        "tight": tight,
        "west": {"k": (-k1, -1), "period": period},
        "k0": {"k": (0, 0), "period": period},
    }


MEAN_CHECK_BANDS = ("mjo", "tight", "k0")  # filtered on the 5S-5N mean


def _amp_rows(lats):
    """Indices of the 5S-5N rows and their cos(lat) weights (summing to 1)."""
    import numpy as np

    lats = np.asarray(lats)
    rows = np.flatnonzero(np.abs(lats) <= AMP_LAT + 1e-6)
    w = np.cos(np.deg2rad(lats[rows]))
    return rows, w / w.sum()


def _east_west_sq(mjo, west, rows, w):
    """Filtered (..., lat, lon) fields -> the cos(lat)-weighted 5S-5N mean square of eastward
    k 1-9 (the MJO band minus its zonal mean) and of westward k 1-9, each (..., lon). Squaring
    before the latitude mean keeps signals north and south of the equator from cancelling."""
    import numpy as np

    e = mjo[..., rows, :].astype(np.float64)
    e = e - e.mean(axis=-1, keepdims=True)
    x = west[..., rows, :].astype(np.float64)
    return np.einsum("...yx,y->...x", e * e, w), np.einsum("...yx,y->...x", x * x, w)


def _running_mean(x, window, axis=0):
    """Centred running mean along `axis`; the window is cut (one-sided) at the ends."""
    import numpy as np

    x = np.moveaxis(x, axis, 0)
    n, h = x.shape[0], window // 2
    c = np.concatenate([np.zeros((1,) + x.shape[1:]), np.cumsum(x, axis=0)])
    i = np.arange(n)
    lo, hi = np.clip(i - h, 0, None), np.clip(i + h + 1, None, n)
    out = (c[hi] - c[lo]) / (hi - lo).reshape((-1,) + (1,) * (x.ndim - 1))
    return np.moveaxis(out, 0, axis)


def _smooth_lon(x):
    """Running mean over +-CHECK_LON_HALF degrees of longitude (periodic), last axis."""
    import numpy as np

    n = round(CHECK_LON_HALF / GRID_RES)
    return np.mean([np.roll(x, s, axis=-1) for s in range(-n, n + 1)], axis=0)


def _check_stats(ms):
    """ms {band: mean square (..., lon)} -> (tight/MJO amplitude, net eastward variance,
    propagating share, k = 0 share of the MJO band's variance), smoothed over longitude."""
    import numpy as np

    s = {b: _smooth_lon(v) for b, v in ms.items()}
    with np.errstate(invalid="ignore", divide="ignore"):
        return (
            np.sqrt(s["tight"] / s["mjo"]),
            s["east"] - s["west"],
            (s["east"] - s["west"]) / (s["east"] + s["west"]),
            s["k0"] / s["mjo"],
        )


CHECK_NAMES = ("tight/MJO amplitude", "net eastward", "propagating share", "k=0 share")


def _check_summary(stats, lons, check_obs):
    """Regional table of the check values for stderr."""
    import numpy as np

    lon360 = np.asarray(lons) % 360
    lines = [
        (
            f"MJO check, 5S-5N (last {check_obs} observed days / forecast / IMERG climate for "
            "the season; net eastward in (mm/day)^2):"
        )
    ]
    order = (1, 2, 0, 3)  # net eastward first
    for region, (w, e) in CHECK_REGIONS.items():
        sel = (lon360 >= w) & (lon360 <= e)
        parts = []
        for j in order:
            r, fmt = stats[j], "+.2f" if j == 1 else ".2f"
            vals = "/".join(
                "n/a" if np.isnan(r[i, sel]).all() else format(np.nanmean(r[i, sel]), fmt)
                for i in range(r.shape[0])
            )
            parts.append(f"{CHECK_NAMES[j]} {vals}")
        lines.append(f"  {region} ({w}-{e}E): " + "; ".join(parts))
    return "\n".join(lines)


def _parse_band(text):
    try:
        ks, ps = str(text).split("/")
        k = tuple(int(v) for v in ks.split("-"))
        p = tuple(float(v) for v in ps.split("-"))
        if len(k) != 2 or len(p) != 2:
            raise ValueError
    except ValueError as exc:
        raise UsageError(f"--tight-band must be K0-K1/P0-P1, e.g. 1-5/30-96; got {text!r}") from exc
    if not (0 <= k[0] <= k[1] <= 20 and 2 <= p[0] < p[1] <= MJO["highpass"]):
        raise UsageError(
            "--tight-band needs 0 <= K0 <= K1 <= 20 and 2 <= P0 < P1 <= "
            f"{MJO['highpass']} days; got {text!r}"
        )
    return {"k": k, "period": p}


def _band_mean(x, lats, axis):
    import numpy as np

    w = np.where(np.abs(lats) <= AMP_LAT + 1e-6, np.cos(np.deg2rad(lats)), 0.0)
    return np.tensordot(x, w / w.sum(), axes=([axis], [0]))


def _phase_of(x, y):
    """Local phase 1..8 of (x, y) = (A, B): P5 (wet) centred on +x, P1 on -x, clockwise."""
    import numpy as np

    theta = np.degrees(np.arctan2(y, x))
    return (np.round(((180 - theta) % 360) / 45).astype(int) % 8) + 1


def _mjo_climate(obs, lats, init, n_fc, annual_cycle, clim_years, bands):
    """From the 5S-5N IMERG record filtered as one series: all-longitude and per-longitude
    std of A (filtered anomaly) and B (its time derivative), and per-phase 90th / 99th
    percentiles of the local amplitude, over days within +-STD_HALF_WINDOW of the forecast's
    middle, a year off each end of clim_years. Also the mean square of each check band over
    the same days, and the calendar-day normal of the running net eastward variance."""
    import numpy as np
    import pandas as pd

    clim = obs.sel(time=slice(str(clim_years[0]), str(clim_years[1])))
    full = clim.values - annual_cycle(clim.time.values)
    anom = _band_mean(full, lats, 1)
    n = anom.shape[0]
    filtered = _filter(
        np.concatenate([anom, np.zeros_like(anom)]),
        n,
        slice(0, n),
        [bands[b] for b in MEAN_CHECK_BANDS],
    )
    check = dict(zip(MEAN_CHECK_BANDS, filtered, strict=True))
    # eastward and westward k 1-9 per 5S-5N row, squared, then averaged over latitude
    rows, w = _amp_rows(lats)
    sub = full[:, rows]
    del full
    mjo_rows, west_rows = _filter(
        np.concatenate([sub, np.zeros_like(sub)]), n, slice(0, n), [MJO, bands["west"]]
    )
    del sub
    east_sq, west_sq = _east_west_sq(mjo_rows, west_rows, np.arange(len(rows)), w)
    del mjo_rows, west_rows
    x = check["mjo"].astype(np.float64)
    b = np.gradient(x, axis=0)

    times = clim.get_index("time")
    net = _running_mean(east_sq - west_sq, CHECK_RUN_DAYS)
    in_years = (times.year >= clim_years[0] + 1) & (times.year <= clim_years[1] - 1)
    doy = np.minimum(times.day_of_year.values, 365) - 1
    normal = np.zeros((365, net.shape[1]))
    np.add.at(normal, doy[in_years], net[in_years])
    normal /= np.maximum(np.bincount(doy[in_years], minlength=365), 1)[:, None]
    half = CHECK_NORMAL_HALF
    normal = np.mean([np.roll(normal, s, axis=0) for s in range(-half, half + 1)], axis=0)
    mid = (init + pd.Timedelta(days=n_fc // 2)).day_of_year
    gap = np.abs(times.day_of_year - mid)
    std_years = (clim_years[0] + 1, clim_years[1] - 1)
    use = (
        (np.minimum(gap, 365 - gap) <= STD_HALF_WINDOW)
        & (times.year >= std_years[0])
        & (times.year <= std_years[1])
    )
    check_ms = {k: (v[use].astype(np.float64) ** 2).mean(axis=0) for k, v in check.items()}
    check_ms["east"], check_ms["west"] = east_sq[use].mean(axis=0), west_sq[use].mean(axis=0)
    x, b = x[use], b[use]
    local_a, local_b = x.std(axis=0), b.std(axis=0)
    xh, yh = x / local_a, b / local_b
    amp, phase = np.hypot(xh, yh), _phase_of(xh, yh)
    pct = np.stack(
        [np.nanpercentile(np.where(phase == p, amp, np.nan), [90, 99], axis=0) for p in range(1, 9)]
    )
    print(
        f"MJO amplitude scale: IMERG {std_years[0]}-{std_years[1]}, {use.sum()} days near day "
        f"{mid}; std of A {x.std():.2f} mm day-1",
        file=sys.stderr,
    )
    return {
        "std_a": float(x.std()),
        "std_b": float(b.std()),
        "local_std_a": local_a,
        "local_std_b": local_b,
        "p90": pct[:, 0],
        "p99": pct[:, 1],
        "p90_all": np.percentile(amp, 90, axis=0),
        "check_ms": check_ms,
        "net_normal": normal,  # (day of year 1..365, lon)
    }


def _parse_years(text):
    try:
        a, b = (int(x) for x in str(text).split("-"))
    except ValueError as exc:
        raise UsageError(f"--clim-years must be START-END, e.g. 2016-2025; got {text!r}") from exc
    if a < 1998 or b < a + 3:
        raise UsageError("--clim-years must start in 1998 or later and span at least 4 years")
    return a, b


# ---------------------------------------------------------------------------
# Skill
# ---------------------------------------------------------------------------


@weather_skill(name="precip-mjo-filter", version=_SKILL_VERSION)
@weather_skill.argument("-i", "--input", type=Dataset("forecast"), required=True, dest="ds")
@weather_skill.argument(
    "--variable",
    "-v",
    default=None,
    help=f"Precipitation-rate variable (default: first of {', '.join(PRECIP_NAMES)}).",
)
@weather_skill.argument(
    "--lat-max",
    type=float,
    default=15.0,
    help="Keep latitudes |lat| <= this (degrees, 5..15, default 15).",
)
@weather_skill.argument(
    "--leadin-days",
    type=int,
    default=730,
    help="Observed days padded in front of the forecast (default 730).",
)
@weather_skill.argument(
    "--window-before",
    type=int,
    default=90,
    help="Observed days kept in the output before the init (default 90).",
)
@weather_skill.argument(
    "--clim-years",
    default="2016-2025",
    help="IMERG years for the annual cycle and amplitude climate, START-END (default 2016-2025).",
)
@weather_skill.argument(
    "--tight-band",
    default=TIGHT_BAND,
    help="Stricter eastward band for the MJO check, K0-K1/P0-P1 (wavenumbers / periods in "
    f"days; default {TIGHT_BAND}).",
)
@weather_skill.argument(
    "--bias-correct",
    action="store_true",
    help="Remove the lead-dependent model bias estimated from Planette ECMWF reforecasts "
    "(ECMWF IFS forecasts only).",
)
@weather_skill.argument(
    "--obs-source",
    default=OBS_SOURCE,
    help="Daily 1.5 degree IMERG archive (imerg_late_<YYYY>.nc): base URL or local folder, or "
    "'dynamical' to read only dynamical.org (default: public bucket). Days the archive lacks "
    "come from dynamical.org.",
)
@weather_skill.argument(
    "--obs-cache",
    default=str(CACHE_DIR),
    help="Folder for downloaded archive years and dynamical.org IMERG blocks "
    "(default ~/.cache/chc-skills/imerg).",
)
@weather_skill.argument(
    "--workers",
    type=int,
    default=8,
    help="Parallel IMERG chunk reads from dynamical.org (default 8).",
)
def precip_mjo_filter(
    ds,
    variable,
    lat_max,
    leadin_days,
    window_before,
    clim_years,
    tight_band,
    bias_correct,
    obs_source,
    obs_cache,
    workers,
    **kwargs,
):
    """Filter an ensemble precipitation forecast into its MJO signal (padded wavenumber-frequency)."""
    import numpy as np
    import pandas as pd
    import xarray as xr
    from weather_skills_core.units import dequantify_dataset

    years = _parse_years(clim_years)
    bands = _check_bands(_parse_band(tight_band))
    if not AMP_LAT <= lat_max <= GRID_LAT_MAX:
        raise UsageError(f"--lat-max must be between {AMP_LAT} and {GRID_LAT_MAX:g}")
    if window_before < 1 or leadin_days < TAPER_DAYS + window_before:
        raise UsageError(
            f"need 1 <= --window-before and --leadin-days >= {TAPER_DAYS} + --window-before "
            "(the first year of the lead-in is tapered)"
        )
    if workers < 1:
        raise UsageError(f"--workers must be at least 1; got {workers}")

    if obs_source != "dynamical" and "://" not in obs_source and not Path(obs_source).is_dir():
        raise UsageError(f"--obs-source {obs_source!r} is not a URL, a folder or 'dynamical'")
    ds = dequantify_dataset(ds)
    source = str(ds.attrs.get("weather_skills_source", ""))
    if bias_correct:
        if source and ("ecmwf" not in source.lower() or "aifs" in source.lower()):
            raise UsageError(
                f"--bias-correct uses ECMWF IFS reforecasts, but the forecast is from {source}; "
                "drop --bias-correct for other models"
            )
        if not source:
            print(
                "WARNING: the input does not name its model; --bias-correct assumes ECMWF IFS",
                file=sys.stderr,
            )
    fc, numbers, init, first_day, lats, lons, grid_note = _forecast_precip(ds, variable, lat_max)
    n_mem, n_fc = fc.shape[:2]
    if leadin_days + n_fc > SERIES_DAYS - 100:
        raise UsageError(f"--leadin-days + forecast days must be below {SERIES_DAYS - 100}")
    if n_fc < SHORT_FORECAST_DAYS:
        print(
            f"WARNING: the forecast has only {n_fc} whole days; the zeros padded after it change "
            f"the filtered result below about {SHORT_FORECAST_DAYS} days, most in the last week. "
            "Compare it only with forecasts of the same length",
            file=sys.stderr,
        )
    valid = pd.date_range(first_day, periods=n_fc, freq="D")
    day_before = first_day - pd.Timedelta(days=1)

    leadin_start = first_day - pd.Timedelta(days=leadin_days)
    obs_start = min(pd.Timestamp(f"{years[0]}-01-01"), leadin_start)
    obs_end = max(pd.Timestamp(f"{years[1]}-12-31"), day_before)
    print(f"Reading IMERG Late {obs_start:%Y-%m-%d}..{obs_end:%Y-%m-%d}", file=sys.stderr)
    obs = _read_obs(obs_start, obs_end, obs_source, obs_cache, workers)
    obs = obs.sel(latitude=lats)
    have = obs.get_index("time")
    if not len(have) or have.max() < day_before:
        if not len(have):
            raise DataError("no IMERG Late days were read")
        newest = have.max() + pd.Timedelta(days=1)
        raise DataError(
            f"IMERG Late ends {have.max():%Y-%m-%d}; the forecast's first whole UTC day is "
            f"{first_day:%Y-%m-%d}, so IMERG must reach {day_before:%Y-%m-%d}. The newest "
            f"usable init is {newest:%Y-%m-%d} 00 UTC"
        )
    obs = _fill_gaps(obs, f"{obs_start:%Y-%m-%d}..{obs_end:%Y-%m-%d}")
    annual_cycle = _fit_annual_cycle(obs, years)

    leadin_times = pd.date_range(leadin_start, day_before, freq="D")
    leadin = obs.sel(time=leadin_times).values.astype(np.float64)

    bias = np.zeros((n_fc, len(lats), len(lons)))
    if bias_correct:
        b = _lead_bias(_planette_precip(first_day, n_fc, lats, lons), obs, annual_cycle, lats)
        bias[: len(b)] = b
        bias[len(b) :] = b[-1]
    obs_anom = leadin - annual_cycle(leadin_times)
    fc_anom = fc - annual_cycle(valid)[None] - bias[None]
    del fc

    n_obs, n_valid = leadin_days, leadin_days + n_fc
    keep = slice(n_obs - window_before, n_valid)
    n_out = keep.stop - keep.start
    # The MJO check also looks at the CHECK_OBS_DAYS before the forecast, so the filtered fields
    # are kept from whichever starts earlier; the output keeps the last n_out days.
    check_obs = min(CHECK_OBS_DAYS, n_obs - TAPER_DAYS)
    wide = slice(n_obs - max(check_obs, window_before), n_valid)
    n_wide = wide.stop - wide.start
    out_days = slice(n_wide - n_out, n_wide)
    rows, row_w = _amp_rows(lats)
    shape = (n_mem, n_out, len(lats), len(lons))
    filtered = np.empty(shape, np.float32)
    westward = np.empty(shape, np.float32)
    east_sq = np.empty((n_mem, n_wide, len(lons)))
    west_sq = np.empty((n_mem, n_wide, len(lons)))
    batch = max(1, MEMBER_BATCH_CELLS // len(lats))
    print(f"Filtering {n_mem} members...", file=sys.stderr)
    for start in range(0, n_mem, batch):
        stop = min(n_mem, start + batch)
        series = np.zeros((SERIES_DAYS, stop - start, len(lats), len(lons)))
        series[:n_obs] = obs_anom[:, None]
        series[n_obs:n_valid] = fc_anom[start:stop].transpose(1, 0, 2, 3)
        east, west = _filter(series, n_valid, wide, [MJO, bands["west"]])
        e2, w2 = _east_west_sq(east, west, rows, row_w)
        east_sq[start:stop], west_sq[start:stop] = e2.transpose(1, 0, 2), w2.transpose(1, 0, 2)
        filtered[start:stop] = east[out_days].transpose(1, 0, 2, 3)
        westward[start:stop] = west[out_days].transpose(1, 0, 2, 3)
    del series, east, west
    obs_series = np.zeros((SERIES_DAYS, len(lats), len(lons)))
    obs_series[:n_obs] = obs_anom
    obs_only = _filter(obs_series, n_obs, keep)
    c = _mjo_climate(obs, lats, first_day, n_fc, annual_cycle, years, bands)

    # MJO check. The tight band, the MJO band and its k = 0 part are filtered on the 5S-5N mean
    # (the filter is linear and works per latitude, so that is the 5S-5N mean of each band's
    # full field); net eastward variance squares each 5S-5N row before averaging.
    obs5, fc5 = _band_mean(obs_anom, lats, 1), _band_mean(fc_anom, lats, 2)
    check = {b: np.empty((n_mem, n_wide, len(lons)), np.float32) for b in MEAN_CHECK_BANDS}
    for start in range(0, n_mem, CHECK_BATCH):
        stop = min(n_mem, start + CHECK_BATCH)
        series = np.zeros((SERIES_DAYS, stop - start, len(lons)))
        series[:n_obs] = obs5[:, None]
        series[n_obs:n_valid] = fc5[start:stop].transpose(1, 0, 2)
        parts = _filter(series, n_valid, wide, [bands[b] for b in MEAN_CHECK_BANDS])
        for b, x in zip(MEAN_CHECK_BANDS, parts, strict=True):
            check[b][start:stop] = x.transpose(1, 0, 2)
    del series
    i_fc = n_wide - n_fc

    def mean_square(days):
        ms = {b: (v[:, days].astype(np.float64) ** 2).mean(axis=(0, 1)) for b, v in check.items()}
        ms["east"], ms["west"] = (
            east_sq[:, days].mean(axis=(0, 1)),
            west_sq[:, days].mean(axis=(0, 1)),
        )
        return ms

    per_window = [
        _check_stats(mean_square(slice(i_fc - check_obs, i_fc))),
        _check_stats(mean_square(slice(i_fc, n_wide))),
        _check_stats(c["check_ms"]),
    ]
    stats = [np.stack(r).astype(np.float32) for r in zip(*per_window, strict=True)]
    if n_fc < SHORT_FORECAST_DAYS:
        for r in stats:
            r[1] = np.nan
    print(_check_summary(stats, lons, check_obs), file=sys.stderr)
    net_run = _running_mean(east_sq - west_sq, CHECK_RUN_DAYS, axis=1)[:, out_days]

    unfiltered = np.empty(shape, np.float32)
    unfiltered[:, :window_before] = obs_anom[-window_before:][None]
    unfiltered[:, window_before:] = fc_anom

    times = pd.date_range(first_day - pd.Timedelta(days=window_before), periods=n_out, freq="D")
    full = ("number", "time", "latitude", "longitude")
    mm = "mm day-1"
    data = {
        "precip_anomaly": (
            full,
            unfiltered,
            {"units": mm, "long_name": "precipitation anomaly from the IMERG annual cycle"},
        ),
        "precip_mjo": (
            full,
            filtered,
            {
                "units": mm,
                "long_name": "MJO-filtered precipitation anomaly",
                "zonal_wavenumber": str(MJO["k"]),
                "period_days": str(MJO["period"]),
                "highpass_days": str(MJO["highpass"]),
                "amplitude_std_a": c["std_a"],
                "amplitude_std_b": c["std_b"],
            },
        ),
        "precip_mjo_obs_only": (
            ("time", "latitude", "longitude"),
            obs_only,
            {
                "units": mm,
                "long_name": "MJO-filtered precipitation anomaly, observations followed by zeros "
                "(no forecast)",
            },
        ),
        "precip_mjo_local_std_a": (
            ("longitude",),
            c["local_std_a"].astype(np.float32),
            {"units": mm, "long_name": f"IMERG seasonal std of the {AMP_LAT}S-{AMP_LAT}N MJO A"},
        ),
        "precip_mjo_local_std_b": (
            ("longitude",),
            c["local_std_b"].astype(np.float32),
            {
                "units": "mm day-2",
                "long_name": f"IMERG seasonal std of the {AMP_LAT}S-{AMP_LAT}N MJO dA/dt",
            },
        ),
        "precip_mjo_clim_amp_p90": (
            ("phase", "longitude"),
            c["p90"].astype(np.float32),
            {"units": "1", "long_name": "IMERG seasonal 90th percentile of local MJO amplitude"},
        ),
        "precip_mjo_clim_amp_p99": (
            ("phase", "longitude"),
            c["p99"].astype(np.float32),
            {"units": "1", "long_name": "IMERG seasonal 99th percentile of local MJO amplitude"},
        ),
        "precip_mjo_clim_amp_p90_all": (
            ("longitude",),
            c["p90_all"].astype(np.float32),
            {"units": "1", "long_name": "IMERG seasonal 90th percentile of local MJO amplitude"},
        ),
    }
    tight = bands["tight"]
    band_text = {
        "tight": f"eastward k {tight['k'][0]}-{tight['k'][1]}, {tight['period'][0]:g}-"
        f"{tight['period'][1]:g} days",
        "west": f"westward k 1-{MJO['k'][1]}, {MJO['period'][0]}-{MJO['period'][1]} days",
    }
    data["precip_mjo_tight_5s5n"] = (
        ("number", "time", "longitude"),
        check["tight"][:, out_days],
        {
            "units": mm,
            "long_name": f"{AMP_LAT}S-{AMP_LAT}N mean precipitation anomaly filtered to "
            f"{band_text['tight']}",
        },
    )
    data["precip_mjo_westward"] = (
        full,
        westward,
        {
            "units": mm,
            "long_name": "precipitation anomaly filtered to the westward mirror of the MJO band "
            f"({band_text['west']})",
            "zonal_wavenumber": f"(-{MJO['k'][1]}, -1)",
            "period_days": str(MJO["period"]),
        },
    )
    window_note = (
        f"check_window: the last {check_obs} observed days before the forecast, the forecast "
        "days (NaN below "
        f"{SHORT_FORECAST_DAYS} days), and the IMERG {years[0] + 1}-{years[1] - 1} days within "
        f"{STD_HALF_WINDOW} days of the forecast's calendar day; {AMP_LAT}S-{AMP_LAT}N, "
        f"smoothed over +-{CHECK_LON_HALF} degrees of longitude. Variances are means over "
        "members and days"
    )
    var_sq = "mm2 day-2"
    net_text = (
        f"cos(lat)-weighted {AMP_LAT}S-{AMP_LAT}N mean square of eastward k 1-{MJO['k'][1]} "
        f"minus that of westward k 1-{MJO['k'][1]}, {MJO['period'][0]}-{MJO['period'][1]} days"
    )
    for name, r, units, long_name in zip(
        (
            "mjo_check_tight_ratio",
            "mjo_check_net_eastward",
            "mjo_check_propagating_share",
            "mjo_check_k0_share",
        ),
        stats,
        ("1", var_sq, "1", "1"),
        (
            f"amplitude (rms) of the tight band ({band_text['tight']}) over that of the MJO band",
            f"net eastward variance: {net_text}",
            (
                "(east - west) / (east + west) of the same variances: -1 westward, 0 standing, "
                "+1 eastward"
            ),
            "share of the MJO band's variance at zonal wavenumber 0",
        ),
        strict=True,
    ):
        data[name] = (
            ("check_window", "longitude"),
            r,
            {"units": units, "long_name": long_name, "comment": window_note},
        )
    half_run = CHECK_RUN_DAYS // 2
    run_note = (
        f"running {CHECK_RUN_DAYS}-day centred mean, one-sided outside "
        "first_centred_day..last_centred_day"
    )
    data["mjo_check_net_eastward_5s5n"] = (
        ("number", "time", "longitude"),
        net_run.astype(np.float32),
        {
            "units": var_sq,
            "long_name": f"net eastward variance, {run_note}: {net_text}",
            "first_centred_day": f"{times[max(0, half_run - (n_wide - n_out))]:%Y-%m-%d}",
            "last_centred_day": f"{times[n_out - 1 - half_run]:%Y-%m-%d}",
        },
    )
    doy = np.minimum(times.day_of_year.values, 365) - 1
    data["mjo_check_net_eastward_normal_5s5n"] = (
        ("time", "longitude"),
        c["net_normal"][doy].astype(np.float32),
        {
            "units": var_sq,
            "long_name": "IMERG normal of mjo_check_net_eastward_5s5n for the calendar day: "
            f"mean over {years[0] + 1}-{years[1] - 1}, smoothed over +-{CHECK_NORMAL_HALF} days",
        },
    )
    out = xr.Dataset(
        data,
        coords={
            "number": numbers,
            "time": times,
            "latitude": lats,
            "longitude": lons,
            "phase": np.arange(1, 9),
            "check_window": ["observed", "forecast", "climate"],
            "is_forecast": ("time", np.asarray(times >= first_day)),
        },
    )
    out["latitude"].attrs.update(standard_name="latitude", units="degrees_north", axis="Y")
    out["longitude"].attrs.update(standard_name="longitude", units="degrees_east", axis="X")
    out["time"].attrs.update(standard_name="time", axis="T")
    out["number"].attrs.update(long_name="ensemble member (0 = control)")
    out["phase"].attrs.update(long_name="local MJO phase (1 dry ... 5 wet, clockwise)")
    out["is_forecast"].attrs.update(long_name="day is forecast (else IMERG lead-in)")
    out.attrs.update(
        {
            "Conventions": ds.attrs.get("Conventions", "CF-1.13"),
            "forecast_reference_time": (
                f"{init:%Y-%m-%d}" if init == init.normalize() else f"{init:%Y-%m-%dT%H:%M}"
            ),
            "first_forecast_day": f"{first_day:%Y-%m-%d}",
            "forecast_regridding": grid_note,
            "method": "Janiga et al. (2018) padded wavenumber-frequency filtering, MJO band",
            "observations": f"{IMERG_DATASET} (dynamical.org), daily means on the 1.5 degree grid"
            + ("" if obs_source == "dynamical" else f", from the archive at {obs_source}"),
            "annual_cycle": f"mean + {N_HARMONICS} harmonics, IMERG {years[0]}-{years[1]}",
            "bias_correction": "Planette ECMWF reforecasts 2006-2024" if bias_correct else "none",
            "amplitude_latitudes": f"{AMP_LAT}S-{AMP_LAT}N",
            "tight_band": band_text["tight"],
            "leadin_days": leadin_days,
        }
    )
    return out


if __name__ == "__main__":
    precip_mjo_filter()
