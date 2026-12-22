# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "bottleneck",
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
"""Filter an ensemble OLR, precipitation or 850/200 hPa wind forecast into MJO, Kelvin, ER,
MRG/TD and low-frequency signals (padded wavenumber-frequency), with an MJO check."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from weather_skills_core import DataError, Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

# Source-to-output transform declaration
# - The field is OLR or precipitation, from the input variable's units (or --field), or a
#   wind level (--field u850 / u200 / v850; m s-1 is ambiguous with a precipitation rate).
# - OLR: a flux in W m-2; a net top-of-atmosphere longwave flux (negative upward) is
#   sign-flipped to OLR. Observations: the ERA5 daily OLR archive (era5_olr_<YYYY>.nc, W m-2,
#   1.5 deg); days ERA5T has not reached are filled with ECMWF lead-1 forecasts.
# - Precipitation: any rate (kg m-2 s-1, mm day-1, mm h-1, m s-1) and IMERG Late (kg m-2 s-1,
#   half-hourly, 0.1 deg) are converted to mm day-1 (1 kg m-2 = 1 mm of water). IMERG is
#   averaged to daily means (the 48 half-hours starting 00 UTC) and area-averaged onto the
#   1.5 deg grid, read from the yearly archive (imerg_late_<YYYY>.nc, `precip` in mm day-1)
#   when it holds them and from dynamical.org otherwise.
# - Wind: m s-1, the level picked from a pressure-level (`vertical`) dim. Observations: the
#   ERA5 30S-30N wind archive (era5_wind_30S30N_<YYYY>.nc, u850 / u200 / v850, daily means,
#   1.5 deg); ERA5T-gap days are the mean of the ECMWF 00 UTC instants either side. Forecast
#   winds without step bounds are instants, averaged linearly in time into UTC days.
# - The forecast's steps (any length; step = interval start) are averaged into whole UTC
#   days, and any regular global grid is area-averaged onto the 1.5 deg grid.
# - Output names: <field>_anomaly, <field>_<wave>, <field>_<wave>_obs_only,
#   <field>_<wave>_local_std_a/b, <field>_<wave>_clim_amp_p90/p99/p90_all, and with the MJO
#   band <field>_mjo_westward, <field>_mjo_tight_5s5n and mjo_check_* (the propagation
#   check compares the tight band with its westward mirror); <field> is olr,
#   precip, u850, u200 or v850, in the field's units.

GRID_RES = 1.5
PRECIP_NAMES = (
    "precipitation_surface",
    "average_precipitation_rate_surface",
    "pr",
    "tp",
    "precip",
    "total_precipitation_24hr",
)
DYNAMICAL_OLR_DATASET = "ecmwf-ifs-ens-forecast-46-day-daily-1-5-degree"
DYNAMICAL_OLR = "net_long_wave_radiation_flux_top_of_atmosphere"
OLR_NAMES = ("olr", DYNAMICAL_OLR, "ttr", "top_net_thermal_radiation", "mtnlwrf")
CACHE_ROOT = Path.home() / ".cache" / "chc-skills"
WIND_NAMES = {
    "u": ("wind_u", "u", "u_component_of_wind", "ua"),
    "v": ("wind_v", "v", "v_component_of_wind", "va"),
}
WIND_UNITS = {"ms-1", "m/s"}
ERA5_WIND = "https://storage.googleapis.com/africa-forecasting-data/era5_wind"


def _wind_field(comp, level):
    word = {"u": "zonal", "v": "meridional"}[comp]
    return {
        "name": f"{level} hPa {word} wind",
        "long": f"{level} hPa {word} wind",
        "obs": "ERA5",
        "units": "m s-1",
        "units_sq": "m2 s-2",
        "units_rate": "m s-1 day-1",
        "wet_sign": 1,  # the phase follows the anomaly: phase 5 = westerly / southerly
        "clim_years": "2006-2022",
        "obs_source": ERA5_WIND,
        "cache": CACHE_ROOT / "era5_wind",
        "lat_extent": 30.0,
        "names": WIND_NAMES[comp],
        "planette": ("pressure", comp, level),
        "archive": "era5_wind_30S30N_{year}.nc",
        "archive_var": f"{comp}{level}",
        "dynamical": ("pressure_level", f"wind_{comp}", level),
        "wind": (comp, level),
    }


# Per field: the observations and their defaults, units, and the sign of "wet" (convection).
FIELDS = {
    "olr": {
        "name": "OLR",
        "long": "OLR",
        "obs": "ERA5",
        "units": "W m-2",
        "units_sq": "W2 m-4",
        "units_rate": "W m-2 day-1",
        "wet_sign": -1,  # low OLR = deep convection
        "clim_years": "2006-2022",
        "obs_source": "https://storage.googleapis.com/africa-forecasting-data/era5",
        "cache": CACHE_ROOT / "era5",
        "lat_extent": 30.0,
        "names": OLR_NAMES,
        "planette": "olr",
        "archive": "era5_olr_{year}.nc",
        "archive_var": "olr",
        "dynamical": (None, DYNAMICAL_OLR, None),
    },
    "precip": {
        "name": "precipitation",
        "long": "precipitation",
        "obs": "IMERG",
        "units": "mm day-1",
        "units_sq": "mm2 day-2",
        "units_rate": "mm day-2",
        "wet_sign": 1,
        "clim_years": "2016-2025",
        "obs_source": "https://storage.googleapis.com/africa-forecasting-data/imerg",
        "cache": CACHE_ROOT / "imerg",
        "lat_extent": 30.0,
        "names": PRECIP_NAMES,
        "planette": "pr",
    },
    "u850": _wind_field("u", 850),
    "u200": _wind_field("u", 200),
    "v850": _wind_field("v", 850),
}
WIND_FIELDS = tuple(f for f in FIELDS if "wind" in FIELDS[f])

# IMERG Late on the 1.5 degree grid: the yearly archive (30S-30N since 2026-12-21; older copies
# 15S-15N) and dynamical.org, cached per 30-day block. A run reads the smallest of these
# latitude extents that covers --lat-max, so --lat-max 15 or less costs half the download.
IMERG_DATASET = "nasa-imerg-analysis-late"
IMERG_VAR = "precipitation_surface"
IMERG_EPOCH = "1998-01-01"  # the store's first half-hour; its shards hold 30 days
IMERG_LAT_EXTENTS = (15.0, 30.0)
BLOCK_DAYS = 30
STEPS_PER_DAY = 48
IMERG_ARCHIVE = "imerg_late_{year}.nc"
IMERG_ARCHIVE_VAR = "precip"
IMERG_MAX_RATE = 500.0  # mm day-1; a 1.5 degree daily mean above this is a retrieval spike: NaN
DAY1_FALLBACK = 3  # an ERA5T-gap day may use the lead 1..3 forecast covering it
MAX_GAP_DAYS = 15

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

# Janiga et al. (2018) bands: zonal wavenumber (positive = eastward), period (days), and the
# running-mean high-pass (days) applied first (None for the low-frequency band, which is what
# that high-pass removes). Kelvin and ER are further limited to between the shallow-water
# dispersion curves of equivalent depth h (m), as in Wheeler and Kiladis (1999).
WAVES = {
    "low": {"label": "Low", "k": (-10, 10), "period": (100, SERIES_DAYS), "highpass": None},
    "mjo": {"label": "MJO", "k": (0, 9), "period": (20, 100), "highpass": 100},
    "kelvin": {
        "label": "Kelvin",
        "k": (1, 14),
        "period": (2.5, 20),
        "highpass": 20,
        "h": (8, 90),
        "dispersion": "kelvin",
    },
    "er": {
        "label": "ER",
        "k": (-10, -1),
        "period": (10, 100),
        "highpass": 100,
        "h": (8, 90),
        "dispersion": "er",
    },
    "mrg_td": {"label": "MRG/TD", "k": (-20, 0), "period": (2.5, 10), "highpass": 20},
}
MJO = WAVES["mjo"]
DEFAULT_WAVES = tuple(WAVES)
WAVE_CHOICES = (*WAVES, "mjo_tight")


def _wave_defs(tight):
    """WAVES plus `mjo_tight`: the tight band (--tight-band) as a wave of its own, written at
    every latitude like the others."""
    return {**WAVES, "mjo_tight": {"label": "MJO tight", **tight, "highpass": MJO["highpass"]}}


EARTH_RADIUS = 6.371e6  # m
BETA = 2 * 7.292e-5 / EARTH_RADIUS  # m-1 s-1 at the equator
GRAVITY = 9.81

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
FLUX_UNITS = {"Wm-2", "W/m2"}


def _norm_units(units):
    return str(units).replace(" ", "").replace("**", "").replace("^", "")


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------


def _pick_dim(ds, preferred):
    from weather_skills_core.standard_dataset import names_for

    return next((n for n in names_for(preferred) if n in ds.dims), None)


def _pick_field(ds, variable, field):
    """(variable, field, factor to the field's units) from -v / --field and the units. A wind
    field (whose m s-1 units are ambiguous with a precipitation rate) needs --field."""
    all_wind = WIND_NAMES["u"] + WIND_NAMES["v"]
    if field is None and (
        variable in all_wind or (variable is None and any(n in ds.data_vars for n in all_wind))
    ):
        if variable is None and any(n in ds.data_vars for n in PRECIP_NAMES + OLR_NAMES):
            pass  # an OLR or precipitation variable is there too: take that one
        else:
            raise UsageError(
                f"the input holds wind; pass --field {', '.join(WIND_FIELDS)} to say which level"
            )
    if field in WIND_FIELDS:
        comp, _ = FIELDS[field]["wind"]
        if variable is None:
            variable = next((n for n in WIND_NAMES[comp] if n in ds.data_vars), None)
            if variable is None:
                raise UsageError(
                    f"pass -v: no {comp} wind variable ({', '.join(WIND_NAMES[comp])}) in the "
                    f"input; available: {', '.join(ds.data_vars)}"
                )
        if variable not in ds.data_vars:
            raise UsageError(
                f"variable {variable!r} not in input; available: {', '.join(ds.data_vars)}"
            )
        raw = ds[variable].attrs.get("units", "")
        if _norm_units(raw) not in WIND_UNITS:
            raise UsageError(f"{variable} has units {raw!r}; wind needs m s-1")
        return variable, field, 1.0
    names = FIELDS[field]["names"] if field else PRECIP_NAMES + OLR_NAMES
    if variable is None:
        variable = next((n for n in names if n in ds.data_vars), None)
        if variable is None:
            if len(ds.data_vars) != 1:
                raise UsageError(
                    f"pass -v: no OLR or precipitation variable ({', '.join(names)}) in the "
                    f"input; available: {', '.join(ds.data_vars)}"
                )
            variable = next(iter(ds.data_vars))
    if variable not in ds.data_vars:
        raise UsageError(
            f"variable {variable!r} not in input; available: {', '.join(ds.data_vars)}"
        )
    raw = ds[variable].attrs.get("units", "")
    units = _norm_units(raw)
    found = "olr" if units in FLUX_UNITS else "precip" if units in RATE_FACTORS else None
    if field is None:
        field = found or ("olr" if variable in OLR_NAMES else "precip")
    if found != field:
        if field == "olr":
            raise UsageError(
                f"{variable} has units {raw!r}; OLR needs a daily-mean flux in W m-2 (run "
                "deaccumulate on accumulated J m-2 fields first)"
            )
        if units in TOTAL_UNITS:
            raise UsageError(
                f"{variable} has units {raw!r}, an accumulated total; a precipitation rate is "
                "needed (run deaccumulate, or divide totals by their period, first)"
            )
        raise UsageError(
            f"{variable} has units {raw!r}; a precipitation rate is needed "
            "(kg m-2 s-1, mm day-1, mm h-1 or m s-1)"
        )
    return variable, field, 1.0 if field == "olr" else RATE_FACTORS[units]


def _cell_edges(x):
    """Edges of the cells centred on coordinates x (monotonic, either direction)."""
    import numpy as np

    x = np.asarray(x, dtype=float)
    mid = (x[1:] + x[:-1]) / 2
    return np.concatenate([[2 * x[0] - mid[0]], mid, [2 * x[-1] - mid[-1]]])


def _grid(lat_extent):
    """The 1.5 degree grid: latitudes -lat_extent..lat_extent ascending, longitudes -180..178.5."""
    import numpy as np

    n_lat = round(2 * lat_extent / GRID_RES) + 1
    return np.linspace(-lat_extent, lat_extent, n_lat), np.arange(-180.0, 180.0, GRID_RES)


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


def _horizontal_weights(src_lat, src_lon, lat_max, lat_extent):
    """Area weights from the forecast grid onto the 1.5 degree grid.

    Returns (grid lats kept, grid lons, lat weights (lat, src_lat), lon weights (lon, src_lon),
    exact), where exact means the forecast already is the 1.5 degree grid. A grid latitude is
    kept when |lat| <= lat_max and the forecast covers its whole cell."""
    import numpy as np

    lats, lons = _grid(lat_extent)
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


def _instant_weights(init, steps):
    """(days, weights (day, step)) for instantaneous values at init + steps (pressure-level
    winds): each UTC day's mean of the field interpolated linearly in time between the
    instants. 00 UTC instants a day apart give each day the mean of its two midnights."""
    import numpy as np
    import pandas as pd

    t = (init + steps).values.astype("datetime64[s]").astype(np.int64)
    first = pd.Timestamp(init + steps[0]).ceil("D")
    last = pd.Timestamp(init + steps[-1]).floor("D")
    days = pd.date_range(first, last - pd.Timedelta(days=1), freq="D")
    weights = np.zeros((len(days), len(t)))
    for i, d in enumerate(days.values.astype("datetime64[s]").astype(np.int64)):
        for j in range(len(t) - 1):
            a, b = max(t[j], d), min(t[j + 1], d + 86400)
            if b <= a:
                continue
            frac = ((a + b) / 2 - t[j]) / (t[j + 1] - t[j])  # position of the overlap's middle
            weights[i, j] += (b - a) * (1 - frac) / 86400.0
            weights[i, j + 1] += (b - a) * frac / 86400.0
    return days, weights


def _forecast(ds, variable, field, lat_max, wind_daily_mean=False):
    """Input forecast -> dict: values (number, day, lat, lon) in the field's units on the 1.5
    degree grid, members, init, first forecast day, lats, lons, a note on the regridding,
    the field and the variable read."""
    import numpy as np
    import pandas as pd
    from weather_skills_core.standard_dataset import detect_spatial_dims
    from weather_skills_core.standard_utils import ensure_normalized_longitude

    variable, field, factor = _pick_field(ds, variable, field)
    lat_extent = FIELDS[field]["lat_extent"]
    if not AMP_LAT <= lat_max <= lat_extent:
        raise UsageError(
            f"--lat-max must be between {AMP_LAT} and {lat_extent:g} for {FIELDS[field]['name']}"
        )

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
    instants = False
    if field in WIND_FIELDS:
        from weather_skills_core.standard_dataset import names_for

        level = FIELDS[field]["wind"][1]
        vdim = next((n for n in (*names_for("vertical"), "pressure_level") if n in da.dims), None)
        if vdim is not None:
            if not np.isclose(da[vdim].values, level).any():
                raise UsageError(
                    f"{variable} has no {level} hPa level (levels: {list(da[vdim].values)})"
                )
            da = da.sel({vdim: level}, method="nearest", drop=True)
        # without a level dim the input is taken to be that level already; pressure-level winds are instants unless the steps carry bounds (interval means)
        instants = not wind_daily_mean and bounds_name not in ds.variables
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
        covers = f"{np.min(lon):g}..{np.max(lon):g} ({len(lon)} points)" if len(lon) else "none"
        raise UsageError(
            "the wavenumber-frequency filter needs every longitude on an evenly spaced grid, "
            f"but the forecast's longitudes are {covers}; a regional box cannot be filtered. "
            "Re-fetch the whole "
            "tropical belt with --bbox 16/-180/-16/180 (or 31/-180/-31/180, or no --bbox), "
            "filter it, then narrow the output to the region"
        )
    # Only the rows that can reach a kept 1.5 degree cell are read.
    rows = np.flatnonzero(np.abs(da.latitude.values) <= lat_max + GRID_RES)
    if len(rows) < 2:
        raise UsageError(f"the forecast has no latitudes within {lat_max:g} degrees")
    da = da.isel(latitude=rows)
    lats, lons, wl, wo, exact = _horizontal_weights(da.latitude.values, lon, lat_max, lat_extent)
    if exact:
        grid_note = "input on the 1.5 degree grid"
    else:
        grid_note = f"area-averaged from a {spacing[0]:g} degree grid onto 1.5 degrees"
        print(f"Regridding the forecast: {grid_note}", file=sys.stderr)

    init = pd.Timestamp(ds["time"].values)
    days, wt = _instant_weights(init, steps) if instants else _daily_weights(init, steps, ends)
    if len(days) < 2:
        raise UsageError(f"the forecast covers {len(days)} whole UTC days; at least 2 are needed")
    used = np.flatnonzero(wt.sum(axis=0) > 0)
    wt = wt[:, used]
    hours = sorted({round(float(h), 3) for h in ((ends - steps) / pd.Timedelta(hours=1))[used]})
    if instants:
        print(
            f"Averaging the {init:%Y-%m-%d %H} UTC init's instantaneous winds (linear in time) "
            f"into UTC days {days[0]:%Y-%m-%d}..{days[-1]:%Y-%m-%d}; pass --wind-daily-mean if "
            "the steps are already daily means",
            file=sys.stderr,
        )
    elif hours != [24.0] or init != init.normalize():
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
    if field == "olr" and np.mean(out) < 0:  # net longwave at the top: negative upward
        out = -out
    return {
        "values": out,
        "numbers": da.number.values,
        "init": init,
        "first_day": days[0],
        "lats": lats,
        "lons": lons,
        "grid_note": grid_note,
        "field": field,
        "variable": variable,
    }


def _on_grid(da, lats, lons, what):
    """da at exactly the 1.5 degree grid's latitudes and longitudes, or exit 1."""
    from weather_skills_core.standard_utils import ensure_normalized_longitude

    da = ensure_normalized_longitude(da, "longitude")
    try:
        da = da.sel(latitude=lats, longitude=lons, method="nearest", tolerance=0.01)
    except KeyError as exc:
        raise DataError(f"{what} is not on the 1.5 degree grid") from exc
    return da.assign_coords(latitude=lats, longitude=lons)


# ---------------------------------------------------------------------------
# Observations: IMERG Late (archive, then dynamical.org) for precipitation
# ---------------------------------------------------------------------------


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


def _imerg_extent(lat_max):
    """The smallest IMERG latitude extent (degrees) that covers lat_max."""
    return next(e for e in IMERG_LAT_EXTENTS if lat_max <= e + 1e-6)


def _read_block(da, b, n_days, workers, extent):
    """Daily-mean IMERG (n_days, lat, lon) in mm day-1 on the grid out to `extent` degrees
    of latitude, for the first n_days of block b. Read in shard-sized pieces in parallel to
    bound memory."""
    from concurrent.futures import ThreadPoolExecutor

    import numpy as np
    import pandas as pd
    from weather_skills_core.standard_utils import is_transient

    lats, lons = _grid(extent)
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


def _download(source, name, cache_dir, complete_after, force=False):
    """Local path of one archive file, or None when the archive lacks it.

    From a folder the file is used in place. From a URL it is downloaded into the cache; a
    file whose last day reaches `complete_after` is kept, a partial one (the current year) is
    downloaded again on every run, and `force` downloads a kept one again."""
    import time
    import urllib.error
    import urllib.request

    import pandas as pd
    import xarray as xr

    if "://" not in source:
        path = Path(source) / name
        return path if path.is_file() else None
    local = Path(cache_dir) / "archive" / name
    if local.is_file() and not force:
        try:
            with xr.open_dataset(local, engine="netcdf4") as f:
                complete = pd.Timestamp(f.time.values[-1]) >= complete_after
        except Exception:  # noqa: BLE001 - a truncated download fails in many ways; re-fetch it
            complete = False
        if complete:
            return local
    url = f"{source.rstrip('/')}/{name}"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=300) as r:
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
        raise DataError(f"could not download {url} ({err}); check the network or pass --obs-source")
    local.parent.mkdir(parents=True, exist_ok=True)
    tmp = local.with_name(f"{local.name}.{os.getpid()}.tmp")
    tmp.write_bytes(body)
    _move_into_cache(tmp, local)
    return local


def _move_into_cache(tmp, target):
    """Move a finished temp file onto its cache name.

    Each run writes its own temp file, so parallel runs can refresh the same cache file (the
    current year's archive is downloaded again on every run). On Windows the move is refused
    while another run has the target open, which lasts only while that run reads it, so the
    move is retried for a minute."""
    import time

    for _ in range(30):
        try:
            tmp.replace(target)
            return
        except PermissionError:
            time.sleep(2)
    tmp.unlink(missing_ok=True)
    raise DataError(f"could not replace {target}: another process keeps it open")


def _archive_year(path, lats, lons):
    """(precip on the grid lats x lons, or None when the file lacks some of lats; the file's
    latitude range) for one yearly IMERG archive file. Other grids exit 1."""
    import numpy as np
    import xarray as xr

    with xr.open_dataset(path, engine="netcdf4") as f:
        da = f[IMERG_ARCHIVE_VAR].load()
    if da.attrs.get("units") != "mm day-1":
        raise DataError(
            f"{path} has {IMERG_ARCHIVE_VAR} in {da.attrs.get('units')!r}, not mm day-1"
        )
    if not (da.longitude.size == lons.size and np.allclose(da.longitude.values, lons)):
        raise DataError(f"{path} is not on the 1.5 degree longitude grid of the IMERG archive")
    span = (float(da.latitude.min()), float(da.latitude.max()))
    try:
        da = da.sel(latitude=lats, method="nearest", tolerance=0.01)
    except KeyError:
        return None, span
    da = da.assign_coords(latitude=lats, longitude=lons)
    return da.transpose("time", "latitude", "longitude"), span


def _read_imerg_archive(source, start, end, cache_dir, extent):
    """Yearly IMERG archive files covering start..end -> list of (time, lat, lon) DataArrays
    on the grid out to `extent` degrees. A file may hold more latitudes than that; a cached
    copy with fewer (an older 15S-15N file) is downloaded again once."""
    import pandas as pd

    lats, lons = _grid(extent)
    parts = []
    for year in range(start.year, end.year + 1):
        name = IMERG_ARCHIVE.format(year=year)
        complete_after = pd.Timestamp(f"{year}-12-31")
        path = _download(source, name, cache_dir, complete_after)
        if path is None:
            continue
        da, span = _archive_year(path, lats, lons)
        if da is None and "://" in source:
            path = _download(source, name, cache_dir, complete_after, force=True)
            if path is None:
                continue
            da, span = _archive_year(path, lats, lons)
        if da is None:
            raise DataError(
                f"the IMERG archive file {path} covers latitudes {span[0]:g}..{span[1]:g}, "
                f"but --lat-max needs {extent:g}S-{extent:g}N. Use --lat-max 15 or less, point "
                "--obs-source at a 30S-30N archive, or pass --obs-source dynamical (slow: reads "
                "about 2 GB of IMERG per 30 days)"
            )
        parts.append(da.sel(time=slice(start, end)))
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


def _read_dynamical(days, cache_dir, workers, extent):
    """IMERG from dynamical.org for the blocks holding `days` -> (time, lat, lon) DataArrays.

    Each 30-day block is cached: whole blocks once, a partial block (the newest) under its
    day count, and read again only when a later day is needed."""
    import numpy as np
    import pandas as pd
    import xarray as xr

    cache_dir.mkdir(parents=True, exist_ok=True)
    tag = f"{IMERG_DATASET}_1p5deg_{int(extent)}S{int(extent)}N"
    lats, lons = _grid(extent)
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
            x = _read_block(da, b, n_days, workers, extent)
            name = f"{tag}_{first:%Y%m%d}" + ("" if n_days == BLOCK_DAYS else f"_{n_days}d")
            tmp = cache_dir / f"{name}.{os.getpid()}.tmp.npy"
            np.save(tmp, x)
            _move_into_cache(tmp, cache_dir / f"{name}.npy")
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


def _read_imerg(start, end, source, cache_dir, workers, extent):
    """IMERG daily precipitation (time, latitude, longitude) in mm day-1 out to `extent`
    degrees of latitude, start..end (or up to the last day available): the archive at
    `source` first, dynamical.org for the rest."""
    import numpy as np
    import pandas as pd
    import xarray as xr

    cache_dir = Path(cache_dir)
    lats, lons = _grid(extent)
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
        put(_read_imerg_archive(source, start, end, cache_dir, extent))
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
        put(_read_dynamical(missing, cache_dir, workers, extent))
    n = int(np.flatnonzero(have).max()) + 1 if have.any() else 0
    # IMERG Late's retrieval spikes (900-3400 mm day-1 over a 1.5 degree cell) become NaN,
    # as in the archive, and are interpolated in time like any missing cell
    spikes = values[:n] > IMERG_MAX_RATE
    if spikes.any():
        print(
            f"  {int(spikes.sum())} IMERG cells above {IMERG_MAX_RATE:g} mm day-1 (retrieval "
            f"spikes) set to NaN on {int(spikes.any(axis=(1, 2)).sum())} days",
            file=sys.stderr,
        )
        values[:n][spikes] = np.nan
    return xr.DataArray(
        values[:n],
        dims=("time", "latitude", "longitude"),
        coords={"time": days[:n], "latitude": lats, "longitude": lons},
    )


# ---------------------------------------------------------------------------
# Observations: ERA5 OLR / wind archives, with ECMWF lead-1 forecasts for days ERA5T lacks
# ---------------------------------------------------------------------------


def _read_era5(field, start, end, source, cache_dir, lats, lons):
    """ERA5 daily OLR (W m-2) or wind (m s-1) (time, latitude, longitude) on the grid,
    start..end (or up to the archive's last day)."""
    import pandas as pd
    import xarray as xr

    f = FIELDS[field]
    parts = []
    for year in range(start.year, end.year + 1):
        path = _download(
            source, f["archive"].format(year=year), cache_dir, pd.Timestamp(f"{year}-12-31")
        )
        if path is None:
            continue
        with xr.open_dataset(path, engine="netcdf4") as ds:
            da = _on_grid(ds[f["archive_var"]], lats, lons, f"the ERA5 archive {path.name}")
            parts.append(da.astype("float32").sel(time=slice(start, end)).load())
    if not parts:
        raise DataError(
            f"no ERA5 {f['name']} archive files ({f['archive'].format(year='<YYYY>')}) for "
            f"{start.year}-{end.year} at {source}"
        )
    obs = xr.concat(parts, dim="time").sortby("time")
    return obs.drop_vars([c for c in obs.coords if c not in obs.dims])


def _gap_forecasts(field, days, lats, lons):
    """Ensemble-mean lead-1 (else lead 2..3) ECMWF OLR or wind for each of `days`:
    [(values, lead)]. A wind day is the mean of the 00 UTC instants either side of it."""
    if not len(days):
        return []
    import dynamical_catalog
    import numpy as np
    import pandas as pd

    group, name, level = FIELDS[field]["dynamical"]
    try:
        kwargs = {"group": group} if group else {}
        da = dynamical_catalog.open(DYNAMICAL_OLR_DATASET, chunks=None, **kwargs)[name]
    except Exception as exc:
        raise DataError(
            f"could not open {DYNAMICAL_OLR_DATASET} on dynamical.org for the {len(days)} days "
            f"ERA5T hasn't reached ({exc}); retry, or pick an init a few days older"
        ) from exc
    if level is not None:
        da = da.sel(pressure_level=level)
    inits = da.get_index("init_time")
    out = []
    for day in days:
        for lead in range(1, DAY1_FALLBACK + 1):
            init = day - pd.Timedelta(days=lead - 1)
            if init not in inits:
                continue
            if level is None:
                fc = da.sel(init_time=init, lead_time=pd.Timedelta(days=lead))
            else:
                fc = da.sel(
                    init_time=init,
                    lead_time=[pd.Timedelta(days=lead - 1), pd.Timedelta(days=lead)],
                ).mean("lead_time")
            fc = _on_grid(fc, lats, lons, DYNAMICAL_OLR_DATASET).mean("ensemble_member").values
            if not np.isnan(fc).any():
                out.append((-fc if field == "olr" and np.mean(fc) < 0 else fc, lead))
                break
        else:
            raise DataError(
                f"no {DYNAMICAL_OLR_DATASET} run covers {day:%Y-%m-%d} at leads "
                f"1-{DAY1_FALLBACK}; pick an init a few days older"
            )
        print(f"  {day:%Y-%m-%d}: not in ERA5 yet, using ECMWF lead {lead}", file=sys.stderr)
    return out


# ---------------------------------------------------------------------------
# Observations for either field
# ---------------------------------------------------------------------------


def _fill_gaps(obs, what, label):
    """Interpolate NaN days in time; exit 1 when more than MAX_NAN_FRACTION are missing."""
    import numpy as np

    bad = np.isnan(obs.values).any(axis=(1, 2))
    if not bad.any():
        return obs
    if bad.mean() > MAX_NAN_FRACTION:
        raise DataError(
            f"{label} has missing cells on {int(bad.sum())} of {len(bad)} days of {what}; "
            "pick other --clim-years"
        )
    print(f"  {int(bad.sum())} {label} days with missing cells interpolated", file=sys.stderr)
    return obs.interpolate_na("time", method="linear").ffill("time").bfill("time")


def _observations(field, start, end, first_day, opts, lats, lons, windows):
    """(obs (time, lat, lon) from start, reaching at least the day before first_day; the
    forecast lead that filled each day, 0 = observed, as a Series on obs's times). OLR fills
    up to MAX_GAP_DAYS after the ERA5 archive's end with ECMWF forecasts; precipitation needs
    IMERG up to the day before first_day. `windows`: the (first, last) days of the climate
    years and of the lead-in, which an ERA5 archive must hold without holes."""
    import numpy as np
    import pandas as pd
    import xarray as xr

    day_before = first_day - pd.Timedelta(days=1)
    label = FIELDS[field]["obs"]
    if field == "precip":
        print(f"Reading IMERG Late {start:%Y-%m-%d}..{end:%Y-%m-%d}", file=sys.stderr)
        extent = _imerg_extent(float(np.abs(lats).max()))
        obs = _read_imerg(start, end, opts["source"], opts["cache"], opts["workers"], extent)
        obs = obs.sel(latitude=lats)
        have = obs.get_index("time")
        if not len(have):
            raise DataError("no IMERG Late days were read")
        if have.max() < day_before:
            raise DataError(
                f"IMERG Late ends {have.max():%Y-%m-%d}; the forecast's first whole UTC day is "
                f"{first_day:%Y-%m-%d}, so IMERG must reach {day_before:%Y-%m-%d}. The newest "
                f"usable init is {have.max() + pd.Timedelta(days=1):%Y-%m-%d} 00 UTC"
            )
        leads = np.zeros(len(have), int)
    else:
        print(
            f"Reading the ERA5 {FIELDS[field]['name']} archive {start.year}-{end.year}",
            file=sys.stderr,
        )
        obs = _read_era5(field, start, end, opts["source"], opts["cache"], lats, lons)
        have = obs.get_index("time")
        if have.min() > start:
            raise DataError(
                f"the ERA5 archive starts {have.min():%Y-%m-%d}; {start:%Y-%m-%d} is needed "
                "(shorten --leadin-days or move --clim-years)"
            )
        # The archive may skip years nobody needs (the wind archive lacks 2023-01-11 to
        # 2024-08-31); only the --clim-years and the lead-in must be complete.
        for (w0, w1), fix in zip(
            windows,
            ("move --clim-years", "pick a later init or shorten --leadin-days"),
            strict=True,
        ):
            days = pd.date_range(w0, min(w1, have.max()), freq="D")
            holes = days[~days.isin(have)]
            if len(holes):
                raise DataError(
                    f"the ERA5 {FIELDS[field]['name']} archive is missing {len(holes)} days "
                    f"({holes[0]:%Y-%m-%d}..{holes[-1]:%Y-%m-%d}) of the {w0:%Y-%m-%d}.."
                    f"{min(w1, have.max()):%Y-%m-%d} needed; {fix}"
                )
        gap = pd.date_range(have.max() + pd.Timedelta(days=1), day_before, freq="D")
        if len(gap) > MAX_GAP_DAYS:
            raise DataError(
                f"the ERA5 archive ends {have.max():%Y-%m-%d}, {len(gap)} days before the "
                f"forecast's first day (at most {MAX_GAP_DAYS} are filled from forecasts); "
                "pick an init up to "
                f"{have.max() + pd.Timedelta(days=MAX_GAP_DAYS + 1):%Y-%m-%d}"
            )
        leads = np.zeros(len(have) + len(gap), int)
        if len(gap):
            filled = _gap_forecasts(field, gap, lats, lons)
            extra = xr.DataArray(
                np.stack([v for v, _ in filled]).astype(np.float32),
                dims=("time", "latitude", "longitude"),
                coords={"time": gap, "latitude": lats, "longitude": lons},
            )
            obs = xr.concat([obs, extra], dim="time")
            leads[len(have) :] = [lead for _, lead in filled]
    obs = _fill_gaps(obs, f"{start:%Y-%m-%d}..{obs.time.values[-1]!s:.10}", label)
    return obs, pd.Series(leads, index=obs.get_index("time"))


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


def _fit_annual_cycle(obs, clim_years, label):
    """Mean + N_HARMONICS harmonics of obs (time, ...) over clim_years -> times -> cycle."""
    import numpy as np

    fit = obs.sel(time=slice(str(clim_years[0]), str(clim_years[1])))
    if fit.sizes["time"] < 365 * 3:
        raise DataError(
            f"only {fit.sizes['time']} {label} days in {clim_years[0]}-{clim_years[1]} "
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


def _planette(field, init, n_steps, lats, lons):
    """Planette ECMWF reforecast OLR (W m-2), precipitation (mm day-1) or wind (m s-1) near
    init's calendar day: ensemble mean (init_time, step, latitude, longitude). Wind is
    stored as 00 UTC instants; consecutive pairs are averaged into days."""
    import numpy as np
    import pandas as pd

    if field in WIND_FIELDS:
        group, comp, level = FIELDS[field]["planette"]
        da = _open_planette(group)[comp].sel(pressure_level=level)
        da = da.isel(init_time=_reforecast_inits(da.get_index("init_time"), init))
        da = da.isel(step=slice(0, n_steps + 1))
        print(
            f"Reading Planette {field} reforecasts ({da.sizes['init_time']} inits)...",
            file=sys.stderr,
        )
        da = _on_grid(da, lats, lons, "the Planette reforecasts").mean("number").load()
        da = da.drop_vars([c for c in da.coords if c not in da.dims])
        steps = da.step.values
        da = 0.5 * (da.isel(step=slice(None, -1)) + da.isel(step=slice(1, None)).values)
        return da.assign_coords(step=pd.to_timedelta(steps[:-1]))

    da = _open_planette("single")[FIELDS[field]["planette"]]
    units = _norm_units(da.attrs.get("units", ""))
    if field == "precip" and units != "kgm-2s-1":
        raise DataError(f"Planette pr has units {da.attrs.get('units')!r}, not kg m-2 s-1")
    da = da.isel(init_time=_reforecast_inits(da.get_index("init_time"), init))
    da = da.isel(step=slice(0, n_steps))
    print(f"Reading Planette reforecasts ({da.sizes['init_time']} inits)...", file=sys.stderr)
    da = _on_grid(da, lats, lons, "the Planette reforecasts").mean("number").load()
    if field == "precip":
        da = da * 86400.0
    elif float(np.nanmean(da.values)) < 0:
        da = -da
    return da.assign_coords(step=pd.to_timedelta(da.step.values))


def _smooth_over_leads(x):
    import numpy as np

    out = np.empty_like(x)
    n = x.shape[0]
    for s in range(n):
        h = min(MAX_LEAD_SMOOTHING, s // 2)
        out[s] = x[max(0, s - h) : min(n, s + h + 1)].mean(axis=0)
    return out


def _lead_bias(rf, obs, annual_cycle, lats, field):
    """Lead-dependent model bias (step, lat, lon): per lead, the mean over reforecast years
    with observations of (rf_anom - beta * obs_anom), beta fitted over 15S-15N, smoothed over
    leads (Janiga et al. 2018 bias step, reduced-noise variant)."""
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
            f"only {len(rf_anom)} reforecast years (2006-2024) fall in the "
            f"{FIELDS[field]['obs']} period read; widen --clim-years to cover at least "
            f"{MIN_BIAS_YEARS}"
        )
    r, o = np.array(rf_anom), np.array(obs_anom)
    w = np.where(np.abs(lats) <= BETA_LAT, np.cos(np.deg2rad(lats)), 0.0)[None, None, :, None]
    beta = (w * r * o).sum(axis=(0, 2, 3)) / (w * o**2).sum(axis=(0, 2, 3))
    bias = _smooth_over_leads((r - beta[None, :, None, None] * o).mean(axis=0))
    print(
        f"Lead bias from {len(rf_anom)} reforecast years; beta day 1 {beta[0]:.2f}, "
        f"day {len(beta)} {beta[-1]:.2f}; mean bias {bias.mean():+.2f} {FIELDS[field]['units']}",
        file=sys.stderr,
    )
    return bias


# ---------------------------------------------------------------------------
# Wavenumber-frequency filtering (Janiga et al. 2018 padded method)
# ---------------------------------------------------------------------------


def _highpass(x, n_valid, window):
    """x minus its centred `window`-day running mean over the first n_valid days of axis 0
    (the windows shrink at both ends); the rest stays zero."""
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
    """Half cosine bell from 0 to 1 over the first TAPER_DAYS of axis 0."""
    import numpy as np

    w = np.ones(x.shape[0])
    w[:TAPER_DAYS] = 0.5 * (1 - np.cos(np.pi * np.arange(TAPER_DAYS) / TAPER_DAYS))
    return x * w.reshape((-1,) + (1,) * (x.ndim - 1))


def _dispersion_frequency(k_east, h, wave):
    """Shallow-water frequency (cycles per day) of a Kelvin or n=1 equatorial Rossby wave of
    zonal wavenumber k_east and equivalent depth h (m)."""
    import numpy as np

    c = np.sqrt(GRAVITY * h)
    k = k_east / EARTH_RADIUS
    if wave == "kelvin":
        omega = c * k
    else:
        omega = -BETA * k / (k**2 + 3 * BETA / c)
    return omega * 86400 / (2 * np.pi)


def _band_mask(n_time, n_lon, band):
    """Boolean (frequency, wavenumber) mask for an FFT over (time, lon).

    numpy's coefficient at frequency f > 0 and wavenumber index m is a wave
    exp(i(m*lon + 2*pi*f*t)), which moves westward for m > 0, so the eastward wavenumber is
    -m * sign(f). The mask is symmetric under (f, m) -> (-f, -m), which keeps the filtered
    field real."""
    import numpy as np

    f = np.fft.fftfreq(n_time)[:, None]
    m = np.fft.fftfreq(n_lon, 1 / n_lon)[None, :]
    k_east = -m * np.sign(f)
    k, period = band["k"], band["period"]
    mask = (
        (np.abs(f) >= 1 / period[1])
        & (np.abs(f) <= 1 / period[0])
        & (k_east >= k[0])
        & (k_east <= k[1])
    )
    if "h" in band:
        with np.errstate(divide="ignore", invalid="ignore"):
            lo = _dispersion_frequency(k_east, band["h"][0], band["dispersion"])
            hi = _dispersion_frequency(k_east, band["h"][1], band["dispersion"])
        mask &= (np.abs(f) >= lo) & (np.abs(f) <= hi)
    return mask


def _filter(series, n_valid, keep, bands):
    """series (time, ..., lon), non-zero for the first n_valid days, and bands {name: band}
    -> {name: filtered[keep] as float32}. One spectrum per high-pass length."""
    import numpy as np
    import scipy.fft

    n_time, n_lon = series.shape[0], series.shape[-1]
    shape = (n_time,) + (1,) * (series.ndim - 2) + (n_lon,)
    out = {}
    for hp in dict.fromkeys(b["highpass"] for b in bands.values()):
        pre = series if hp is None else _highpass(series, n_valid, hp)
        spectrum = scipy.fft.fft2(_taper(pre), axes=(0, -1), workers=-1)
        del pre
        for name, band in bands.items():
            if band["highpass"] != hp:
                continue
            mask = _band_mask(n_time, n_lon, band).reshape(shape)
            x = scipy.fft.ifft2(spectrum * mask, axes=(0, -1), workers=-1).real
            out[name] = x[keep].astype(np.float32)
        del spectrum
    return {name: out[name] for name in bands}


# ---------------------------------------------------------------------------
# MJO check
# ---------------------------------------------------------------------------


def _check_bands(tight):
    """The bands behind the MJO check besides the MJO band: the tight band and its westward
    mirror (the propagation check: net eastward variance and propagating share), the MJO
    band's westward mirror (written for display beside the MJO band), and the MJO band's
    k = 0 part. The tight band's eastward part is the tight band minus its zonal mean."""
    k1, period, hp = MJO["k"][1], MJO["period"], MJO["highpass"]
    tk0, tk1 = tight["k"]
    return {
        "tight": {**tight, "highpass": hp},
        "west": {"k": (-tk1, -max(tk0, 1)), "period": tight["period"], "highpass": hp},
        "mjo_west": {"k": (-k1, -1), "period": period, "highpass": hp},
        "k0": {"k": (0, 0), "period": period, "highpass": hp},
    }


def _propagation_sq(series, n_valid, keep, check, rows, w):
    """series (time, ..., lat, lon) -> the 5S-5N mean squares of the tight band's eastward
    part and of its westward mirror (`_east_west_sq`), filtered on the 5S-5N rows only."""
    parts = _filter(
        series[..., rows, :],
        n_valid,
        keep,
        {"east": check["tight"], "west": check["west"]},
    )
    import numpy as np

    return _east_west_sq(parts["east"], parts["west"], np.arange(parts["east"].shape[-2]), w)


MEAN_CHECK_BANDS = ("mjo", "tight", "k0")  # filtered on the 5S-5N mean


def _amp_rows(lats):
    """Indices of the 5S-5N rows and their cos(lat) weights (summing to 1)."""
    import numpy as np

    lats = np.asarray(lats)
    rows = np.flatnonzero(np.abs(lats) <= AMP_LAT + 1e-6)
    w = np.cos(np.deg2rad(lats[rows]))
    return rows, w / w.sum()


def _east_west_sq(east, west, rows, w):
    """Filtered (..., lat, lon) fields -> the cos(lat)-weighted 5S-5N mean square of the
    eastward band less its zonal mean (its k = 0 part) and of the westward band, each
    (..., lon). Squaring before the latitude mean keeps signals north and south of the
    equator from cancelling."""
    import numpy as np

    e = east[..., rows, :].astype(np.float64)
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


def _check_summary(stats, lons, check_obs, field):
    """Regional table of the check values for stderr."""
    import numpy as np

    f = FIELDS[field]
    lon360 = np.asarray(lons) % 360
    lines = [
        (
            f"MJO check, 5S-5N (last {check_obs} observed days / forecast / {f['obs']} climate "
            f"for the season; net eastward in ({f['units']})^2):"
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
    if not (0 <= k[0] <= k[1] <= 20 and k[1] >= 1 and 2 <= p[0] < p[1] <= MJO["highpass"]):
        raise UsageError(
            "--tight-band needs 0 <= K0 <= K1 <= 20, K1 >= 1 and 2 <= P0 < P1 <= "
            f"{MJO['highpass']} days; got {text!r}"
        )
    return {"k": k, "period": p}


# ---------------------------------------------------------------------------
# Climate: amplitude scale and percentiles per wave, and the MJO check's climate
# ---------------------------------------------------------------------------


def _band_mean(x, lats, axis):
    """cos(lat)-weighted mean over |lat| <= AMP_LAT along `axis` of an ndarray."""
    import numpy as np

    w = np.where(np.abs(lats) <= AMP_LAT + 1e-6, np.cos(np.deg2rad(lats)), 0.0)
    return np.tensordot(x, w / w.sum(), axes=([axis], [0]))


def _phase_of(x, y):
    """Local phase 1..8 of (x, y), the wet-signed (A, B): P5 (wet) centred on +x, P1 on -x,
    clockwise."""
    import numpy as np

    theta = np.degrees(np.arctan2(y, x))
    return (np.round(((180 - theta) % 360) / 45).astype(int) % 8) + 1


def _wave_climate(obs, lats, init, n_fc, annual_cycle, clim_years, waves, check, field, defs):
    """From the observed record filtered as one series, per wave: the all-longitude and
    per-longitude std of A (the 5S-5N filtered anomaly) and B (its time derivative), and
    per-phase 90th / 99th percentiles of the local amplitude, over days within
    +-STD_HALF_WINDOW of the forecast's middle, a year off each end of clim_years. With the
    MJO check (`check`: its bands), also the mean square of each check band over the same
    days, and the calendar-day normal of the running net eastward variance."""
    import numpy as np
    import pandas as pd

    f = FIELDS[field]
    clim = obs.sel(time=slice(str(clim_years[0]), str(clim_years[1])))
    full = clim.values - annual_cycle(clim.time.values)
    anom = _band_mean(full, lats, 1)
    n = anom.shape[0]
    bands = {w: defs[w] for w in waves}
    if check:
        bands.update({"mjo": MJO, "tight": check["tight"], "k0": check["k0"]})
    filtered = _filter(np.concatenate([anom, np.zeros_like(anom)]), n, slice(0, n), bands)

    times = clim.get_index("time")
    mid = (init + pd.Timedelta(days=n_fc // 2)).day_of_year
    gap = np.abs(times.day_of_year - mid)
    std_years = (clim_years[0] + 1, clim_years[1] - 1)
    in_years = (times.year >= std_years[0]) & (times.year <= std_years[1])
    use = (np.minimum(gap, 365 - gap) <= STD_HALF_WINDOW) & in_years

    out = {}
    for w in waves:
        x = filtered[w].astype(np.float64)
        b = np.gradient(x, axis=0)
        x, b = x[use], b[use]
        local_a, local_b = x.std(axis=0), b.std(axis=0)
        xh, yh = f["wet_sign"] * x / local_a, f["wet_sign"] * b / local_b
        amp, phase = np.hypot(xh, yh), _phase_of(xh, yh)
        pct = np.stack(
            [
                np.nanpercentile(np.where(phase == p, amp, np.nan), [90, 99], axis=0)
                for p in range(1, 9)
            ]
        )
        out[w] = {
            "std_a": float(x.std()),
            "std_b": float(b.std()),
            "local_std_a": local_a,
            "local_std_b": local_b,
            "p90": pct[:, 0],
            "p99": pct[:, 1],
            "p90_all": np.percentile(amp, 90, axis=0),
        }
    print(
        f"Wave amplitude scale: {f['obs']} {std_years[0]}-{std_years[1]}, {use.sum()} days near "
        f"day {mid}; std of A: "
        + ", ".join(f"{defs[w]['label']} {v['std_a']:.2f}" for w, v in out.items())
        + f" {f['units']}",
        file=sys.stderr,
    )
    if not check:
        return out, None

    # the tight band and its westward mirror per 5S-5N row, squared, then averaged over latitude
    rows, wts = _amp_rows(lats)
    sub = full[:, rows]
    del full
    east_sq, west_sq = _propagation_sq(
        np.concatenate([sub, np.zeros_like(sub)]), n, slice(0, n), check, slice(None), wts
    )
    del sub
    net = _running_mean(east_sq - west_sq, CHECK_RUN_DAYS)
    doy = np.minimum(times.day_of_year.values, 365) - 1
    normal = np.zeros((365, net.shape[1]))
    np.add.at(normal, doy[in_years], net[in_years])
    normal /= np.maximum(np.bincount(doy[in_years], minlength=365), 1)[:, None]
    half = CHECK_NORMAL_HALF
    normal = np.mean([np.roll(normal, s, axis=0) for s in range(-half, half + 1)], axis=0)
    ms = {b: (filtered[b][use].astype(np.float64) ** 2).mean(axis=0) for b in MEAN_CHECK_BANDS}
    ms["east"], ms["west"] = east_sq[use].mean(axis=0), west_sq[use].mean(axis=0)
    return out, {"ms": ms, "net_normal": normal}


def _parse_years(text):
    try:
        a, b = (int(x) for x in str(text).split("-"))
    except ValueError as exc:
        raise UsageError(f"--clim-years must be START-END, e.g. 2016-2025; got {text!r}") from exc
    if a < 1979 or b < a + 3:
        raise UsageError("--clim-years must start in 1979 or later and span at least 4 years")
    return a, b


# ---------------------------------------------------------------------------
# Skill
# ---------------------------------------------------------------------------


@weather_skill(name="tropical-wave-filter", version=_SKILL_VERSION)
@weather_skill.argument(
    "-i",
    "--input",
    type=Dataset("forecast"),
    required=True,
    dest="ds",
    help="Forecast Zarr covering the whole tropical belt: every longitude and at least 5S-5N "
    "(fetch e.g. --bbox 16/-180/-16/180). A regional box exits 2: filter the belt, then narrow "
    "the output to the region.",
)
@weather_skill.argument(
    "--variable",
    "-v",
    default=None,
    help="OLR (or top-of-atmosphere net longwave) or precipitation-rate variable (default: the "
    "first known OLR or precipitation name in the input).",
)
@weather_skill.argument(
    "--field",
    choices=("olr", "precip", "u850", "u200", "v850"),
    default=None,
    help="olr, precip, or a wind level u850, u200, v850 (default: from the variable's units, "
    "W m-2 = olr, a rate = precip; winds need --field).",
)
@weather_skill.argument(
    "--wind-daily-mean",
    action="store_true",
    help="Wind steps are already daily means (interval starting at the step). By default "
    "pressure-level winds without step bounds are instants, averaged linearly into days.",
)
@weather_skill.argument(
    "--waves",
    action="append",
    choices=WAVE_CHOICES,
    default=None,
    help="Wave band to filter; repeat for several (default: low, mjo, kelvin, er, mrg_td). "
    "mjo_tight is the --tight-band band at every latitude, for maps.",
)
@weather_skill.argument(
    "--lat-max",
    type=float,
    default=15.0,
    help="Keep latitudes |lat| <= this (degrees, at least 5 and at most 30; default 15).",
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
    help="Observed days kept in the output before the first forecast day (default 90).",
)
@weather_skill.argument(
    "--clim-years",
    default=None,
    help="Observed years for the annual cycle and amplitude climate, START-END (default "
    "2006-2022 for olr and winds, 2016-2025 for precip).",
)
@weather_skill.argument(
    "--tight-band",
    default="1-5/30-96",
    help="Stricter eastward band for the MJO check, K0-K1/P0-P1 (wavenumbers / periods in "
    "days; default 1-5/30-96).",
)
@weather_skill.argument(
    "--bias-correct",
    action="store_true",
    help="Remove the lead-dependent model bias estimated from Planette ECMWF reforecasts "
    "(ECMWF IFS forecasts only).",
)
@weather_skill.argument(
    "--obs-source",
    default=None,
    help="Observation archive: a base URL or a folder (default: the public bucket; "
    "era5_olr_<YYYY>.nc for olr, era5_wind_30S30N_<YYYY>.nc for winds, imerg_late_<YYYY>.nc "
    "for precip). For precip, 'dynamical' "
    "reads only dynamical.org; days the archive lacks come from there.",
)
@weather_skill.argument(
    "--obs-cache",
    default=None,
    help="Folder for downloaded archive years (and dynamical.org IMERG blocks) (default "
    "~/.cache/chc-skills/era5, era5_wind or imerg).",
)
@weather_skill.argument(
    "--workers",
    type=int,
    default=8,
    help="Parallel IMERG chunk reads from dynamical.org (default 8).",
)
def tropical_wave_filter(
    ds,
    variable,
    field,
    wind_daily_mean,
    waves,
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
    """Filter an ensemble OLR, precipitation or 850/200 hPa wind forecast into MJO, Kelvin,
    ER, MRG/TD and low-frequency signals (Janiga et al. 2018 padded wavenumber-frequency
    method), with an MJO check of how much of the MJO band moves east."""
    import numpy as np
    import pandas as pd
    import xarray as xr
    from weather_skills_core.units import dequantify_dataset

    waves = list(dict.fromkeys(waves or DEFAULT_WAVES))
    tight = _parse_band(tight_band)
    defs = _wave_defs(tight)
    if window_before < 1 or leadin_days < TAPER_DAYS + window_before:
        raise UsageError(
            f"need 1 <= --window-before and --leadin-days >= {TAPER_DAYS} + --window-before "
            "(the first year of the lead-in is tapered)"
        )
    if workers < 1:
        raise UsageError(f"--workers must be at least 1; got {workers}")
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

    fc = _forecast(ds, variable, field, lat_max, wind_daily_mean)
    field = fc["field"]
    f = FIELDS[field]
    prefix = field
    years = _parse_years(clim_years or f["clim_years"])
    obs_source = obs_source or f["obs_source"]
    if field != "precip" and obs_source == "dynamical":
        raise UsageError(
            f"--obs-source dynamical is for precip; {f['name']} comes from the ERA5 archive"
        )
    if obs_source != "dynamical" and "://" not in obs_source and not Path(obs_source).is_dir():
        raise UsageError(f"--obs-source {obs_source!r} is not a URL, a folder or 'dynamical'")
    opts = {"source": obs_source, "cache": Path(obs_cache or f["cache"]), "workers": workers}
    print(f"Field: {f['name']} ({fc['variable']}); waves: {', '.join(waves)}", file=sys.stderr)

    values, numbers, init, first_day = fc["values"], fc["numbers"], fc["init"], fc["first_day"]
    lats, lons = fc["lats"], fc["lons"]
    n_mem, n_fc = values.shape[:2]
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
    windows = [
        (pd.Timestamp(f"{years[0]}-01-01"), pd.Timestamp(f"{years[1]}-12-31")),
        (leadin_start, day_before),
    ]
    obs, gap_leads = _observations(field, obs_start, obs_end, first_day, opts, lats, lons, windows)
    annual_cycle = _fit_annual_cycle(obs, years, f["obs"])

    leadin_times = pd.date_range(leadin_start, day_before, freq="D")
    leadin = obs.sel(time=leadin_times).values.astype(np.float64)
    leadin_gap = gap_leads.reindex(leadin_times).values

    bias = np.zeros((n_fc, len(lats), len(lons)))
    if bias_correct:
        b = _lead_bias(
            _planette(field, first_day, n_fc, lats, lons), obs, annual_cycle, lats, field
        )
        bias[: len(b)] = b
        bias[len(b) :] = b[-1]
    obs_anom = leadin - annual_cycle(leadin_times)
    for i in np.flatnonzero(leadin_gap):
        obs_anom[i] -= bias[leadin_gap[i] - 1]
    fc_anom = values - annual_cycle(valid)[None] - bias[None]
    del values

    check = _check_bands(tight) if "mjo" in waves else None
    bands = {w: defs[w] for w in waves}
    if check:
        bands["mjo_west"] = check["mjo_west"]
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
    filtered = {b: np.empty(shape, np.float32) for b in bands}
    east_sq = np.empty((n_mem, n_wide, len(lons))) if check else None
    west_sq = np.empty((n_mem, n_wide, len(lons))) if check else None
    batch = max(1, MEMBER_BATCH_CELLS // len(lats))
    print(f"Filtering {n_mem} members x {len(waves)} waves...", file=sys.stderr)
    for start in range(0, n_mem, batch):
        stop = min(n_mem, start + batch)
        series = np.zeros((SERIES_DAYS, stop - start, len(lats), len(lons)))
        series[:n_obs] = obs_anom[:, None]
        series[n_obs:n_valid] = fc_anom[start:stop].transpose(1, 0, 2, 3)
        parts = _filter(series, n_valid, wide, bands)
        if check:
            e2, w2 = _propagation_sq(series, n_valid, wide, check, rows, row_w)
            east_sq[start:stop] = e2.transpose(1, 0, 2)
            west_sq[start:stop] = w2.transpose(1, 0, 2)
        del series
        for b, x in parts.items():
            filtered[b][start:stop] = x[out_days].transpose(1, 0, 2, 3)
        del parts
    obs_series = np.zeros((SERIES_DAYS, len(lats), len(lons)))
    obs_series[:n_obs] = obs_anom
    obs_only = _filter(obs_series, n_obs, keep, {w: defs[w] for w in waves})
    del obs_series
    climate, check_clim = _wave_climate(
        obs, lats, first_day, n_fc, annual_cycle, years, waves, check, field, defs
    )

    times = pd.date_range(first_day - pd.Timedelta(days=window_before), periods=n_out, freq="D")
    full = ("number", "time", "latitude", "longitude")
    units = f["units"]
    unfiltered = np.empty(shape, np.float32)
    unfiltered[:, :window_before] = obs_anom[-window_before:][None]
    unfiltered[:, window_before:] = fc_anom
    data = {
        f"{prefix}_anomaly": (
            full,
            unfiltered,
            {
                "units": units,
                "long_name": f"{f['long']} anomaly from the {f['obs']} annual cycle (unfiltered)",
            },
        )
    }
    for w in waves:
        band, label, c = defs[w], defs[w]["label"], climate[w]
        data[f"{prefix}_{w}"] = (
            full,
            filtered[w],
            {
                "units": units,
                "long_name": f"{label}-filtered {f['long']} anomaly",
                "zonal_wavenumber": str(band["k"]),
                "period_days": str(band["period"]),
                "highpass_days": str(band["highpass"]),
                "equivalent_depth_m": str(band.get("h")),
                "amplitude_std_a": c["std_a"],
                "amplitude_std_b": c["std_b"],
            },
        )
        data[f"{prefix}_{w}_obs_only"] = (
            ("time", "latitude", "longitude"),
            obs_only[w],
            {
                "units": units,
                "long_name": f"{label}-filtered {f['long']} anomaly, observations followed by "
                "zeros (no forecast)",
            },
        )
        for name, u, text in (
            ("local_std_a", units, f"filtered {f['long']} anomaly"),
            (
                "local_std_b",
                f["units_rate"],
                f"time derivative of the filtered {f['long']} anomaly",
            ),
        ):
            data[f"{prefix}_{w}_{name}"] = (
                ("longitude",),
                c[name].astype(np.float32),
                {
                    "units": u,
                    "long_name": f"{f['obs']} seasonal std of the {AMP_LAT}S-{AMP_LAT}N {label} "
                    f"{text}",
                },
            )
        for name, q in (("p90", 90), ("p99", 99)):
            data[f"{prefix}_{w}_clim_amp_{name}"] = (
                ("phase", "longitude"),
                c[name].astype(np.float32),
                {
                    "units": "1",
                    "long_name": f"{f['obs']} seasonal {q}th percentile of the local {label} "
                    "amplitude per phase",
                },
            )
        data[f"{prefix}_{w}_clim_amp_p90_all"] = (
            ("longitude",),
            c["p90_all"].astype(np.float32),
            {
                "units": "1",
                "long_name": f"{f['obs']} seasonal 90th percentile of the local {label} amplitude",
            },
        )

    coords = {
        "number": numbers,
        "time": times,
        "latitude": lats,
        "longitude": lons,
        "phase": np.arange(1, 9),
        "is_forecast": ("time", np.asarray(times >= first_day)),
    }
    band_text = {
        "tight": f"eastward k {tight['k'][0]}-{tight['k'][1]}, {tight['period'][0]:g}-"
        f"{tight['period'][1]:g} days",
        "tight_west": f"westward k {max(tight['k'][0], 1)}-{tight['k'][1]}, "
        f"{tight['period'][0]:g}-{tight['period'][1]:g} days",
        "west": f"westward k 1-{MJO['k'][1]}, {MJO['period'][0]}-{MJO['period'][1]} days",
    }
    if check:
        # MJO check. The tight band, the MJO band and its k = 0 part are filtered on the 5S-5N
        # mean (the filter is linear and works per latitude, so that is the 5S-5N mean of each
        # band's full field); net eastward variance squares each 5S-5N row before averaging.
        obs5, fc5 = _band_mean(obs_anom, lats, 1), _band_mean(fc_anom, lats, 2)
        mean_bands = {"mjo": MJO, "tight": check["tight"], "k0": check["k0"]}
        five = {b: np.empty((n_mem, n_wide, len(lons)), np.float32) for b in mean_bands}
        for start in range(0, n_mem, CHECK_BATCH):
            stop = min(n_mem, start + CHECK_BATCH)
            series = np.zeros((SERIES_DAYS, stop - start, len(lons)))
            series[:n_obs] = obs5[:, None]
            series[n_obs:n_valid] = fc5[start:stop].transpose(1, 0, 2)
            for b, x in _filter(series, n_valid, wide, mean_bands).items():
                five[b][start:stop] = x.transpose(1, 0, 2)
            del series
        i_fc = n_wide - n_fc

        def mean_square(days):
            ms = {
                b: (v[:, days].astype(np.float64) ** 2).mean(axis=(0, 1)) for b, v in five.items()
            }
            ms["east"] = east_sq[:, days].mean(axis=(0, 1))
            ms["west"] = west_sq[:, days].mean(axis=(0, 1))
            return ms

        per_window = [
            _check_stats(mean_square(slice(i_fc - check_obs, i_fc))),
            _check_stats(mean_square(slice(i_fc, n_wide))),
            _check_stats(check_clim["ms"]),
        ]
        stats = [np.stack(r).astype(np.float32) for r in zip(*per_window, strict=True)]
        if n_fc < SHORT_FORECAST_DAYS:
            for r in stats:
                r[1] = np.nan
        print(_check_summary(stats, lons, check_obs, field), file=sys.stderr)
        net_daily = (east_sq - west_sq)[:, out_days]
        net_run = _running_mean(east_sq - west_sq, CHECK_RUN_DAYS, axis=1)[:, out_days]

        data[f"{prefix}_mjo_tight_5s5n"] = (
            ("number", "time", "longitude"),
            five["tight"][:, out_days],
            {
                "units": units,
                "long_name": f"{AMP_LAT}S-{AMP_LAT}N mean {f['long']} anomaly filtered to "
                f"{band_text['tight']}",
            },
        )
        data[f"{prefix}_mjo_westward"] = (
            full,
            filtered["mjo_west"],
            {
                "units": units,
                "long_name": f"{f['long']} anomaly filtered to the westward mirror of the MJO "
                f"band ({band_text['west']})",
                "zonal_wavenumber": f"(-{MJO['k'][1]}, -1)",
                "period_days": str(MJO["period"]),
            },
        )
        window_note = (
            f"check_window: the last {check_obs} observed days before the forecast, the "
            f"forecast days (NaN below {SHORT_FORECAST_DAYS} days), and the {f['obs']} "
            f"{years[0] + 1}-{years[1] - 1} days within {STD_HALF_WINDOW} days of the "
            f"forecast's calendar day; {AMP_LAT}S-{AMP_LAT}N, smoothed over +-{CHECK_LON_HALF} "
            "degrees of longitude. Variances are means over members and days"
        )
        net_text = (
            f"cos(lat)-weighted {AMP_LAT}S-{AMP_LAT}N mean square of the tight band "
            f"({band_text['tight']}, less its zonal mean) minus that of its westward mirror "
            f"({band_text['tight_west']})"
        )
        for name, r, u, long_name in zip(
            (
                "mjo_check_tight_ratio",
                "mjo_check_net_eastward",
                "mjo_check_propagating_share",
                "mjo_check_k0_share",
            ),
            stats,
            ("1", f["units_sq"], "1", "1"),
            (
                (
                    f"amplitude (rms) of the tight band ({band_text['tight']}) over that of the "
                    "MJO band"
                ),
                f"net eastward variance: {net_text}",
                (
                    "(east - west) / (east + west) of the same variances: -1 westward, 0 "
                    "standing, +1 eastward"
                ),
                "share of the MJO band's variance at zonal wavenumber 0",
            ),
            strict=True,
        ):
            data[name] = (
                ("check_window", "longitude"),
                r,
                {"units": u, "long_name": long_name, "comment": window_note},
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
                "units": f["units_sq"],
                "long_name": f"net eastward variance, {run_note}: {net_text}",
                "first_centred_day": f"{times[max(0, half_run - (n_wide - n_out))]:%Y-%m-%d}",
                "last_centred_day": f"{times[n_out - 1 - half_run]:%Y-%m-%d}",
            },
        )
        data["mjo_check_net_eastward_daily_5s5n"] = (
            ("number", "time", "longitude"),
            net_daily.astype(np.float32),
            {
                "units": f["units_sq"],
                "long_name": f"net eastward variance, each day (not smoothed): {net_text}",
            },
        )
        doy = np.minimum(times.day_of_year.values, 365) - 1
        data["mjo_check_net_eastward_normal_5s5n"] = (
            ("time", "longitude"),
            check_clim["net_normal"][doy].astype(np.float32),
            {
                "units": f["units_sq"],
                "long_name": f"{f['obs']} normal of mjo_check_net_eastward_5s5n for the calendar "
                f"day: mean over {years[0] + 1}-{years[1] - 1}, smoothed over "
                f"+-{CHECK_NORMAL_HALF} days",
            },
        )
        coords["check_window"] = ["observed", "forecast", "climate"]

    out = xr.Dataset(data, coords=coords)
    out["latitude"].attrs.update(standard_name="latitude", units="degrees_north", axis="Y")
    out["longitude"].attrs.update(standard_name="longitude", units="degrees_east", axis="X")
    out["time"].attrs.update(standard_name="time", axis="T")
    out["number"].attrs.update(long_name="ensemble member (0 = control)")
    out["phase"].attrs.update(long_name="local wave phase (1 dry ... 5 wet, clockwise)")
    out["is_forecast"].attrs.update(long_name=f"day is forecast (else {f['obs']} lead-in)")
    if field == "precip":
        observations = f"{IMERG_DATASET} (dynamical.org), daily means on the 1.5 degree grid" + (
            "" if obs_source == "dynamical" else f", from the archive at {obs_source}"
        )
    else:
        observations = f"ERA5 daily {f['name']} from the archive at {obs_source}"
    attrs = {
        "Conventions": ds.attrs.get("Conventions", "CF-1.13"),
        "field": field,
        "forecast_reference_time": (
            f"{init:%Y-%m-%d}" if init == init.normalize() else f"{init:%Y-%m-%dT%H:%M}"
        ),
        "first_forecast_day": f"{first_day:%Y-%m-%d}",
        "forecast_regridding": fc["grid_note"],
        "method": "Janiga et al. (2018) padded wavenumber-frequency filtering",
        "observations": observations,
        "annual_cycle": f"mean + {N_HARMONICS} harmonics, {f['obs']} {years[0]}-{years[1]}",
        "bias_correction": "Planette ECMWF reforecasts 2006-2024" if bias_correct else "none",
        "amplitude_latitudes": f"{AMP_LAT}S-{AMP_LAT}N",
        "leadin_days": leadin_days,
    }
    if check:
        attrs["tight_band"] = band_text["tight"]
        attrs["propagation_check"] = (
            f"net eastward variance and propagating share compare the tight band "
            f"({band_text['tight']}) with its westward mirror ({band_text['tight_west']})"
        )
    if field != "precip":
        attrs["era5t_gap_days"] = int((leadin_gap > 0).sum())
    out.attrs.update(attrs)
    return out


if __name__ == "__main__":
    tropical_wave_filter()
