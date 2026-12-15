# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.1.1",
#   "cftime",
#   "dask",
#   "gcsfs",
#   "numpy",
#   "pandas",
#   "xarray",
#   "zarr",
# ]
# ///
"""Fetch daily-mean ERA5 on the 1.5 degree S2S grid (1959 to 2023-01-10) from WeatherBench2's public store."""

# Source: WeatherBench2's daily ERA5 (gs://weatherbench2/datasets/era5_daily/, anonymous),
# conservatively regridded to 1.5 degrees (240 x 121, poles included), the grid of the
# ECMWF extended-range forecasts on dynamical.org and the Planette reforecasts. Each day is
# the mean of the 24 hourly fields valid 00..23 UTC; `<name>_max` / `<name>_min` are their
# daily maximum / minimum. Stored as 48-day global chunks per variable, so a window costs
# the same for any --bbox and grows with the number of 48-day blocks touched.
#
# Source -> output:
# - Dims (time, longitude, latitude) and (time, level, longitude, latitude) are transposed to
#   (time, [level,] latitude, longitude). Longitude 0..358.5 -> [-180, 180), ascending;
#   latitude stays south to north.
# - Variables keep their WeatherBench2 names, except rainfall: total_precipitation_24hr is
#   written as `precip` (_OUTPUT_NAMES). -v also takes the short aliases in _ALIASES.
# - units: GRIB `**` exponents respelled (`kg m**-2` -> `kg m-2`), `(0 - 1)` -> `1`, and
#   `m of water equivalent` -> `m` (same units, udunits spelling). Then every field in `K`
#   -> `degree_Celsius`, and mean_sea_level_pressure / surface_pressure (and their _max /
#   _min) `Pa` -> `hPa`. Other fields keep their units, signs included:
#   mean_top_net_long_wave_radiation_flux is net downward, so OLR is its negative.
# - standard_name from _STANDARD_NAMES where CF has a matching entry; cell_methods
#   `time: mean` / `time: maximum` / `time: minimum`.
# - total_precipitation_24hr is the 00-24 UTC total of the day in m (checked against ARCO-ERA5
#   hourly sums); it becomes a `mm day-1` rate named `precip`, standard_name
#   lwe_precipitation_rate.
# - `level` (hPa) gets units / long_name / positive attrs.

from __future__ import annotations

import sys

from weather_skills_core import DataError, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.0"

_STORE = (
    "gs://weatherbench2/datasets/era5_daily/"
    "1959-2023_01_10-1h-240x121_equiangular_with_poles_conservative.zarr"
)
_LAST_DAY = "2023-01-10"
# Short alias -> WeatherBench2 name.
_ALIASES = {
    "olr": "mean_top_net_long_wave_radiation_flux",
    "tcw": "total_column_water",
    "tcwv": "total_column_water_vapour",
    "sst": "sea_surface_temperature",
    "t2m": "2m_temperature",
    "d2m": "2m_dewpoint_temperature",
    "u10": "10m_u_component_of_wind",
    "v10": "10m_v_component_of_wind",
    "msl": "mean_sea_level_pressure",
    "sp": "surface_pressure",
    "u": "u_component_of_wind",
    "v": "v_component_of_wind",
    "w": "vertical_velocity",
    "q": "specific_humidity",
    "t": "temperature",
    "z": "geopotential",
    "swvl1": "volumetric_soil_water_layer_1",
    "tp": "total_precipitation_24hr",
    "precip": "total_precipitation_24hr",
}
# Store name -> name written (with any _max / _min suffix kept): rainfall is always precip.
_OUTPUT_NAMES = {"total_precipitation_24hr": "precip"}
_UNIT_SPELLING = {"(0 - 1)": "1", "m of water equivalent": "m"}
_HPA = ("mean_sea_level_pressure", "surface_pressure")
_STANDARD_NAMES = {
    "2m_temperature": "air_temperature",
    "temperature": "air_temperature",
    "2m_dewpoint_temperature": "dew_point_temperature",
    "sea_surface_temperature": "sea_surface_temperature",
    "10m_u_component_of_wind": "eastward_wind",
    "u_component_of_wind": "eastward_wind",
    "10m_v_component_of_wind": "northward_wind",
    "v_component_of_wind": "northward_wind",
    "specific_humidity": "specific_humidity",
    "geopotential": "geopotential",
    "vertical_velocity": "lagrangian_tendency_of_air_pressure",
    "mean_sea_level_pressure": "air_pressure_at_mean_sea_level",
    "surface_pressure": "surface_air_pressure",
    "total_column_water_vapour": "atmosphere_mass_content_of_water_vapor",
    "total_precipitation_24hr": "lwe_precipitation_rate",
}
# Daily totals in m, served as rates.
_DAILY_TOTALS = ("total_precipitation_24hr",)
_CELL_METHODS = {"": "time: mean", "_max": "time: maximum", "_min": "time: minimum"}
_READ_ATTEMPTS = 3


def _open_store(state):
    """Open the store lazily (metadata only), at most once per run."""
    if "ds" not in state:
        import xarray as xr

        try:
            state["ds"] = xr.open_zarr(_STORE, storage_options={"token": "anon"}, chunks={})
        except Exception as exc:  # noqa: BLE001 - classified below
            raise DataError(
                f"could not open WeatherBench2's ERA5 store ({type(exc).__name__}: "
                f"{str(exc)[:200]}); check the network and retry"
            ) from None
    return state["ds"]


def _close_sessions():
    """Close the HTTP sessions zarr opened to GCS. On Windows the interpreter otherwise
    never exits: zarr closes its event loop at exit, and the proactor loop waits forever on
    the sockets the sessions keep alive."""
    import contextlib

    try:
        import gcsfs
        from zarr.core.sync import sync
    except ImportError:
        return
    for fs in list(gcsfs.GCSFileSystem._cache.values()):
        session = getattr(fs, "_session", None)
        if fs.asynchronous and session is not None and not session.closed:
            with contextlib.suppress(Exception):  # best-effort cleanup
                sync(session.close())


def _split_stat(name):
    """'2m_temperature_max' -> ('2m_temperature', '_max'); a base name -> (name, '')."""
    for suffix in ("_max", "_min"):
        if name.endswith(suffix):
            return name[: -len(suffix)], suffix
    return name, ""


def _resolve_variables(tokens, available):
    """Aliases -> store names, order kept, duplicates dropped."""
    names = []
    for token in tokens:
        base, suffix = _split_stat(token)
        name = _ALIASES.get(base, base) + suffix
        if name not in available:
            served = sorted(available)
            raise UsageError(
                f"not in WeatherBench2 daily ERA5: {token!r}. Aliases: "
                f"{', '.join(f'{k}={v}' for k, v in _ALIASES.items())}. "
                f"Available: {', '.join(served)}"
            )
        if name not in names:
            names.append(name)
    return names


def _parse_years(text):
    """'1981-2022', '1997,2015' or a mix -> sorted unique years."""
    years = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        first, _, last = part.partition("-")
        try:
            first, last = int(first), int(last or first)
        except ValueError:
            raise UsageError(
                f"--years takes years and ranges like 1981-2022,1997; got {text!r}"
            ) from None
        if last < first:
            raise UsageError(f"--years range {part!r} is reversed")
        years.update(range(first, last + 1))
    if not years:
        raise UsageError("--years is empty")
    return sorted(years)


def _parse_window(text):
    import pandas as pd

    start, sep, end = text.partition("/")
    try:
        if not sep:
            raise ValueError
        start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    except ValueError:
        raise UsageError(f"--window takes YYYY-MM-DD/YYYY-MM-DD; got {text!r}") from None
    if end < start:
        raise UsageError(f"--window {text!r} ends before it starts")
    return start, end


def _shift_to_year(start, end, year):
    """The window moved to start in ``year``, keeping its length; Feb 29 -> Feb 28."""
    import calendar

    import pandas as pd

    day = start.day
    if start.month == 2 and day == 29 and not calendar.isleap(year):
        day = 28
    new_start = pd.Timestamp(year=year, month=start.month, day=day)
    return new_start, new_start + (end - start)


def _days(windows):
    """Every day of every window, sorted, unique."""
    import pandas as pd

    parts = [pd.date_range(s, e, freq="D") for s, e in windows]
    return pd.DatetimeIndex(sorted(set().union(*parts)))


def _list_variables(ds):
    aliases = {v: k for k, v in _ALIASES.items()}
    for name in sorted(ds.data_vars):
        da = ds[name]
        base, _ = _split_stat(name)
        alias = f" (-v {aliases[base]})" if base in aliases and name == base else ""
        levels = " [levels]" if "level" in da.dims else ""
        print(
            f"  {name}{alias}\t{da.attrs.get('units', '')}\t{da.attrs.get('long_name', '')}{levels}"
        )
    levels = ", ".join(str(int(v)) for v in ds["level"].values)
    print(f"Pressure levels (hPa, --level): {levels}")


@weather_skill(name="era5-1p5-fetch", version=_SKILL_VERSION)
@weather_skill.argument("--start-time")
@weather_skill.argument("--end-time")
@weather_skill.argument(
    "--window",
    action="append",
    help="A date window START/END (YYYY-MM-DD/YYYY-MM-DD, inclusive); repeat for several.",
)
@weather_skill.argument(
    "--years",
    help=(
        "Repeat every window in each of these years, keeping its month, day and length "
        "(e.g. 1981-2022, or 1997,2015 for analog years)."
    ),
)
@weather_skill.argument("--bbox")
@weather_skill.argument("--variable", "-v", action="append")
@weather_skill.argument(
    "--level",
    type=int,
    action="append",
    help="Pressure level in hPa for pressure-level fields (repeatable). Default: all 13.",
)
@weather_skill.argument(
    "--workers",
    type=int,
    default=16,
    help="Parallel chunk reads (default 16).",
)
@weather_skill.argument(
    "--list-variables",
    action="store_true",
    probe=True,
    help=(
        "Print every variable (name, alias, units, long name, whether it has levels) and the "
        "pressure levels on stdout, then exit. Does not download fields."
    ),
)
@weather_skill.argument(
    "--probe-latest",
    nargs="?",
    const="",
    metavar="IDENT",
    probe=True,
    help="Print the store's last day (YYYY-MM-DD) on stdout and exit. IDENT is ignored.",
)
def fetch(
    start_time,
    end_time,
    window,
    years,
    bbox,
    variable,
    level,
    workers,
    list_variables,
    probe_latest,
    **kwargs,
):
    """Fetch daily-mean ERA5 on the 1.5 degree S2S grid (1959 to 2023-01-10) from WeatherBench2's public store."""
    try:
        return _fetch(
            start_time, end_time, window, years, bbox, variable, level, workers,
            list_variables, probe_latest,
        )  # fmt: skip
    finally:
        _close_sessions()


def _fetch(
    start_time, end_time, window, years, bbox, variable, level, workers, list_variables,
    probe_latest,
):  # fmt: skip
    state = {}
    if probe_latest is not None:
        ds = _open_store(state)
        print(str(ds["time"].values[-1])[:10])
        return
    if list_variables:
        _list_variables(_open_store(state))
        return

    import dask
    import numpy as np
    import pandas as pd
    import xarray as xr
    from weather_skills_core.cf import stamp_cf_attrs
    from weather_skills_core.standard_utils import (
        bbox_subset,
        ensure_normalized_longitude,
        is_transient,
    )
    from weather_skills_core.units import convert_dataarray, stamp_data_interval

    # --- what to read --------------------------------------------------------
    if not variable:
        raise UsageError(
            "pass -v (e.g. -v olr -v tcw); run --list-variables for the names and aliases"
        )
    if (start_time is None) != (end_time is None):
        raise UsageError("pass --start-time and --end-time together")
    if workers < 1:
        raise UsageError(f"--workers must be at least 1; got {workers}")
    windows = [_parse_window(w) for w in (window or [])]
    if start_time is not None:
        start, end = pd.Timestamp(start_time), pd.Timestamp(end_time)
        if end < start:
            raise UsageError("--end-time is before --start-time")
        windows.append((start, end))
    if not windows:
        raise UsageError("pass --start-time/--end-time or at least one --window")
    if years:
        windows = [_shift_to_year(s, e, y) for y in _parse_years(years) for s, e in windows]
    days = _days(windows)

    src = _open_store(state)
    names = _resolve_variables(variable, src.data_vars)
    has_level = [n for n in names if "level" in src[n].dims]
    levels = None
    if level:
        if not has_level:
            raise UsageError(
                "--level applies to pressure-level fields only (u, v, w, q, t, z, ...); "
                f"none of {names} has levels"
            )
        levels = sorted(set(level), reverse=True)
        missing = [lv for lv in levels if lv not in src["level"].values]
        if missing:
            have = ", ".join(str(int(v)) for v in src["level"].values)
            raise UsageError(f"no pressure level {missing} hPa in the store; levels: {have}")

    # --- when ----------------------------------------------------------------
    store_days = src.get_index("time")
    idx = store_days.get_indexer(days)
    kept = idx >= 0
    first, last = f"{store_days[0]:%Y-%m-%d}", f"{store_days[-1]:%Y-%m-%d}"
    if not kept.any():
        raise DataError(f"the store holds {first}..{last}; none of the requested days are in it")
    if not kept.all():
        lost = days[~kept]
        print(
            f"Warning: {len(lost)} requested days are outside the store ({first}..{last}), "
            f"e.g. {lost[0]:%Y-%m-%d}; dropped.",
            file=sys.stderr,
        )

    # --- where ---------------------------------------------------------------
    ds = src[names].isel(time=idx[kept])
    if levels is not None:
        ds = ds.sel(level=levels)
    elif not has_level:
        ds = ds.drop_vars("level", errors="ignore")
    if bbox:
        ds = bbox_subset(ds, bbox, lat_dim="latitude", lon_dim="longitude")
    else:
        ds = ensure_normalized_longitude(ds, lon_dim="longitude")
    ds = ds.sortby("longitude")
    order = ("time", "level", "latitude", "longitude")
    ds = xr.Dataset({n: ds[n].transpose(*[d for d in order if d in ds[n].dims]) for n in names})

    print(
        f"Reading {int(kept.sum())} days in {len(windows)} window(s) over "
        f"{ds.sizes['latitude']}x{ds.sizes['longitude']} cells: {', '.join(names)}",
        file=sys.stderr,
    )
    for attempt in range(_READ_ATTEMPTS):
        try:
            with dask.config.set(scheduler="threads", num_workers=workers):
                out = ds.load()
            break
        except MemoryError:
            raise DataError(
                "ran out of memory; narrow --bbox, the windows, --level or -v"
            ) from None
        except Exception as exc:  # noqa: BLE001 - classified below
            if attempt < _READ_ATTEMPTS - 1 and is_transient(exc):
                print(f"Transient read error ({type(exc).__name__}); retrying.", file=sys.stderr)
                continue
            raise DataError(
                f"reading WeatherBench2's ERA5 store failed ({type(exc).__name__}: "
                f"{str(exc)[:200]}); check the network and retry"
            ) from None

    # --- metadata and units --------------------------------------------------
    for name in names:
        base, suffix = _split_stat(name)
        attrs_in = out[name].attrs
        units = attrs_in.get("units")
        units = _UNIT_SPELLING.get(units, units)
        if isinstance(units, str):
            units = units.replace("**", "")
        if not units:
            raise DataError(f"WeatherBench2 {name!r} carries no units")
        attrs = {
            "units": units,
            "long_name": attrs_in.get("long_name") or name,
            "cell_methods": _CELL_METHODS[suffix],
        }
        if base in _STANDARD_NAMES:
            attrs["standard_name"] = _STANDARD_NAMES[base]
        out[name] = out[name].astype(np.float32)
        out[name].attrs = attrs
        if base in _DAILY_TOTALS and units == "m":
            out[name].attrs["units"] = "m day-1"
            out[name], _ = convert_dataarray(out[name], "mm day-1")
        elif units == "K":
            out[name], _ = convert_dataarray(out[name], "degree_Celsius")
        elif base in _HPA and units == "Pa":
            out[name], _ = convert_dataarray(out[name], "hPa")
    out = out.rename(
        {
            name: _OUTPUT_NAMES[base] + suffix
            for name in out.data_vars
            for base, suffix in [_split_stat(name)]
            if base in _OUTPUT_NAMES
        }
    )
    if "level" in out.coords:
        out["level"].attrs = {"units": "hPa", "long_name": "pressure level", "positive": "down"}
    out.attrs = {
        "Conventions": "CF-1.13",
        "title": "ERA5 daily means on the 1.5 degree grid (WeatherBench2)",
        "institution": "European Centre for Medium-Range Weather Forecasts",
        "source": _STORE,
        "weather_skills_source": "weatherbench2-era5-daily",
        "era5_windows": "; ".join(f"{s:%Y-%m-%d}/{e:%Y-%m-%d}" for s, e in windows),
    }
    stamp_cf_attrs(out)
    return stamp_data_interval(out, period="1 day")


if __name__ == "__main__":
    fetch()
