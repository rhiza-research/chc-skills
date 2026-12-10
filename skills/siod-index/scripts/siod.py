# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "cftime",
#   "netCDF4",
#   "numpy",
#   "pandas",
#   "xarray",
#   "zarr",
# ]
# ///
"""Compute the Subtropical Indian Ocean Dipole (SIOD) index from NOAA OISST monthly SST or from a gridded SST-anomaly Zarr."""

from __future__ import annotations

import sys
import time

from weather_skills_core import DataError, Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

# Behera & Yamagata (2001) boxes, as used by the RAMP Lab SIOD Monitor
# (https://ubramplab.org/tools/siod/). N/W/S/E.
WEST_BBOX = (-27.0, 55.0, -37.0, 65.0)  # south of Madagascar
EAST_BBOX = (-18.0, 90.0, -28.0, 100.0)  # west of Australia
BOX_TEXT = {
    "west": "55E-65E, 37S-27S",
    "east": "90E-100E, 28S-18S",
}

# NOAA OISST v2.1 monthly means, 0.25 degrees, 1981-09 on (NOAA PSL OPeNDAP).
PSL_URL = "https://psl.noaa.gov/thredds/dodsC/Datasets/noaa.oisst.v2.highres/sst.mon.mean.nc"
RETRY_SLEEPS_S = (10, 30)

# RAMP Lab's 1991-2020 SD of the observed index (deg C), for standardising forecasts.
DEFAULT_SD = 0.70
CITATION = (
    "Behera, S. K. and Yamagata, T. (2001), Subtropical SST dipole events in the southern "
    "Indian Ocean, GRL 28, 327-330; RAMP Lab SIOD Monitor, https://ubramplab.org/tools/siod/"
)


def _parse_years(spec: str):
    try:
        a, b = spec.split("-", 1)
        lo, hi = int(a), int(b)
    except ValueError:
        raise UsageError(f"--reference takes YYYY-YYYY; got {spec!r}.") from None
    if lo > hi:
        raise UsageError(f"--reference {spec}: the first year is after the last.")
    return lo, hi


# ----------------------------------------------------------------------------- box means


def _box_mean(field, lat, lon, bbox, lat_weighted):
    """Mean of ``field`` over the cells whose centres lie in an N/W/S/E box.

    ``lat``/``lon`` are the field's spatial dim names; longitudes may be -180..180 or 0..360.
    Plain cell mean by default (as RAMP Lab), cos(latitude) weighted with ``lat_weighted``.
    """
    import numpy as np

    north, west, south, east = bbox
    lons = field[lon] % 360
    keep_lat = (field[lat] >= south) & (field[lat] <= north)
    keep_lon = (lons >= west % 360) & (lons <= east % 360)
    boxed = field.isel({lat: np.nonzero(keep_lat.values)[0], lon: np.nonzero(keep_lon.values)[0]})
    if boxed.sizes[lat] == 0 or boxed.sizes[lon] == 0:
        return None
    if lat_weighted:
        weights = np.cos(np.deg2rad(boxed[lat]))
        return boxed.weighted(weights).mean((lat, lon))
    return boxed.mean((lat, lon))


# ----------------------------------------------------------------------------- observed


def _read_box(bbox):
    """Monthly OISST SST (deg C) over a box from NOAA PSL, as (time, lat, lon)."""
    import xarray as xr

    north, west, south, east = bbox
    last = None
    for attempt in range(len(RETRY_SLEEPS_S) + 1):
        try:
            with xr.open_dataset(PSL_URL) as ds:
                return ds["sst"].sel(lat=slice(south, north), lon=slice(west, east)).load()
        except Exception as exc:  # noqa: BLE001 - OPeNDAP raises OSError/RuntimeError variants
            last = exc
            if attempt < len(RETRY_SLEEPS_S):
                wait = RETRY_SLEEPS_S[attempt]
                print(f"  NOAA PSL read failed ({exc}); retrying in {wait} s", file=sys.stderr)
                time.sleep(wait)
    raise DataError(
        f"could not read OISST monthly SST from NOAA PSL ({last}); it throttles busy "
        "clients, so try again in a few minutes."
    )


def run_lengths_flag(values, threshold, min_len):
    """+1 / -1 on months in runs of at least ``min_len`` beyond +/-threshold, else 0.

    NaN breaks a run and is never flagged.
    """
    import numpy as np

    out = np.zeros(len(values), dtype="int8")
    for sign in (1, -1):
        beyond = np.isfinite(values) & (sign * values > threshold)
        start = None
        for k, b in enumerate([*beyond, False]):
            if b and start is None:
                start = k
            elif not b and start is not None:
                if k - start >= min_len:
                    out[start:k] = sign
                start = None
    return out


def _phase(std, threshold):
    import numpy as np

    phase = np.where(std > threshold, 1, np.where(std < -threshold, -1, 0)).astype("int8")
    return phase


def observed(reference, lat_weighted, phase_threshold, event_threshold, event_months):
    """The observed monthly index as a Dataset on ``time``."""
    import numpy as np
    import pandas as pd
    import xarray as xr

    lo, hi = reference
    boxes = {}
    for name, bbox in (("west", WEST_BBOX), ("east", EAST_BBOX)):
        sst = _read_box(bbox)
        times = pd.DatetimeIndex(sst["time"].values)
        sst = sst.assign_coords(time=times.to_period("M").to_timestamp().values)
        boxes[name] = _box_mean(sst, "lat", "lon", bbox, lat_weighted)
    sst = xr.Dataset({f"{k}_sst": v for k, v in boxes.items()}).reset_coords(drop=True)
    t = pd.DatetimeIndex(sst["time"].values)
    in_ref = (t.year >= lo) & (t.year <= hi)
    if len(set(t.year[in_ref])) < hi - lo + 1:
        raise UsageError(
            f"--reference {lo}-{hi} is not fully inside the OISST record "
            f"({t.min():%Y-%m} to {t.max():%Y-%m})."
        )
    ref = sst.isel(time=np.nonzero(in_ref)[0])
    clim = ref.groupby("time.month").mean()
    anom = sst.groupby("time.month") - clim
    out = xr.Dataset(
        {
            "siod": anom["west_sst"] - anom["east_sst"],
            "west_anomaly": anom["west_sst"],
            "east_anomaly": anom["east_sst"],
            "west_sst": sst["west_sst"],
            "east_sst": sst["east_sst"],
        }
    ).drop_vars("month", errors="ignore")
    sd = float(out["siod"].isel(time=np.nonzero(in_ref)[0]).std(ddof=1))
    std = out["siod"] / sd
    out["siod_std"] = std
    out["siod_std_3mo"] = std.rolling(time=3, center=True, min_periods=3).mean()
    out["siod_phase"] = ("time", _phase(std.values, phase_threshold))
    out["siod_event"] = (
        "time",
        run_lengths_flag(out["siod_std_3mo"].values, event_threshold, event_months),
    )
    ends = (t + pd.offsets.MonthBegin(1)).values
    out = out.assign_coords(time_bounds=(("time", "nv"), np.stack([t.values, ends], axis=1)))
    out["time"].attrs.update(standard_name="time", long_name="month", bounds="time_bounds")
    out.attrs.update(
        weather_skills_source="oisst",
        source="NOAA OISST v2.1 monthly mean SST (NOAA PSL), " + PSL_URL,
        data_interval="1 month",
    )
    return out, sd


# ----------------------------------------------------------------------------- the skill


@weather_skill(name="siod-index", version=_SKILL_VERSION)
@weather_skill.argument(
    "-i",
    "--input",
    type=Dataset("spatial"),
    dest="ds",
    help="SST anomaly Zarr (forecast or observed). Omit to use NOAA OISST monthly SST.",
)
@weather_skill.argument(
    "--variable", "-v", help="With --input: the SST anomaly variable (e.g. sst_anomaly)."
)
@weather_skill.argument("--start-time", help="Observed mode: first month to keep.")
@weather_skill.argument("--end-time", help="Observed mode: last month to keep.")
@weather_skill.argument(
    "--reference",
    default="1991-2020",
    help="Observed mode: climatology and SD years, YYYY-YYYY. Default: 1991-2020.",
)
@weather_skill.argument(
    "--lat-weighted",
    action="store_true",
    help="Weight box means by cos(latitude). Default: plain cell means (RAMP Lab).",
)
@weather_skill.argument(
    "--sd",
    type=float,
    help="With --input: SD (deg C) that standardises the index. Default: 0.70.",
)
@weather_skill.argument(
    "--phase-threshold",
    type=float,
    default=0.5,
    help="Phase beyond +/- this many SD. Default: 0.5.",
)
@weather_skill.argument(
    "--event-threshold",
    type=float,
    default=1.0,
    help="Observed mode: event when the 3-month mean is beyond +/- this many SD. Default: 1.0.",
)
@weather_skill.argument(
    "--event-months",
    type=int,
    default=3,
    help="Observed mode: months the 3-month mean must stay beyond it. Default: 3.",
)
def siod_index(
    ds,
    variable,
    start_time,
    end_time,
    reference,
    lat_weighted,
    sd,
    phase_threshold,
    event_threshold,
    event_months,
    **kwargs,
):
    """Compute the Subtropical Indian Ocean Dipole (SIOD) index from NOAA OISST monthly SST or from a gridded SST-anomaly Zarr."""
    import numpy as np
    import pandas as pd
    import xarray as xr
    from weather_skills_core.standard_dataset import detect_spatial_dims
    from weather_skills_core.units import dequantify_dataset

    if phase_threshold < 0 or event_threshold < 0:
        raise UsageError("thresholds must be >= 0.")
    if event_months < 1:
        raise UsageError("--event-months must be >= 1.")
    weighting = "cos(latitude) weighted" if lat_weighted else "plain cell mean"

    if ds is None:
        if variable or sd is not None:
            raise UsageError("-v and --sd need --input; without it the skill reads OISST.")
        ref = _parse_years(reference)
        out, sd_used = observed(ref, lat_weighted, phase_threshold, event_threshold, event_months)
        if start_time or end_time:
            t = pd.DatetimeIndex(out["time"].values)
            keep = np.ones(len(t), bool)
            if start_time:
                keep &= t >= pd.Timestamp(start_time).to_period("M").to_timestamp()
            if end_time:
                keep &= t <= pd.Timestamp(end_time)
            if not keep.any():
                raise UsageError(
                    f"no month in the window; OISST runs {t.min():%Y-%m} to {t.max():%Y-%m}."
                )
            out = out.isel(time=np.nonzero(keep)[0])
        units = "degree_Celsius"
        ref_text = f"{ref[0]}-{ref[1]}"
    else:
        if not variable:
            raise UsageError("--input needs -v, the SST anomaly variable.")
        if variable not in ds.data_vars:
            raise UsageError(
                f"variable {variable!r} not in input; available: {', '.join(ds.data_vars)}"
            )
        if start_time or end_time or reference != "1991-2020":
            raise UsageError("--start-time, --end-time and --reference are for observed mode.")
        ds = dequantify_dataset(ds)
        lat, lon = detect_spatial_dims(ds)
        da = ds[variable]
        west = _box_mean(da, lat, lon, WEST_BBOX, lat_weighted)
        east = _box_mean(da, lat, lon, EAST_BBOX, lat_weighted)
        missing = [n for n, b in (("west", west), ("east", east)) if b is None]
        if missing:
            raise UsageError(
                f"the input has no cells in the {' and '.join(missing)} box "
                f"({'; '.join(BOX_TEXT[m] for m in missing)}); fetch at least 15/50/-40/105."
            )
        sd_used = DEFAULT_SD if sd is None else sd
        if sd_used <= 0:
            raise UsageError("--sd must be > 0.")
        out = xr.Dataset({"siod": west - east, "west_anomaly": west, "east_anomaly": east})
        out["siod_std"] = out["siod"] / sd_used
        phase = xr.apply_ufunc(lambda v: _phase(v, phase_threshold), out["siod_std"])
        out["siod_phase"] = phase.where(np.isfinite(out["siod_std"]))
        for name, coord in ds.coords.items():
            if name in (lat, lon) or name in out.coords or name in out.dims:
                continue
            if coord.ndim == 0 or set(coord.dims).isdisjoint({lat, lon}):
                out = out.assign_coords({name: coord})
        units = da.attrs.get("units", "degree_Celsius")
        ref_text = "of the input's anomalies"

    attrs = {
        "siod": ("SIOD index, west box minus east box SST anomaly", units),
        "west_anomaly": (f"west box SST anomaly ({BOX_TEXT['west']})", units),
        "east_anomaly": (f"east box SST anomaly ({BOX_TEXT['east']})", units),
        "west_sst": (f"west box mean SST ({BOX_TEXT['west']})", "degree_Celsius"),
        "east_sst": (f"east box mean SST ({BOX_TEXT['east']})", "degree_Celsius"),
        "siod_std": (f"standardized SIOD index (siod / {sd_used:.3f})", "1"),
        "siod_std_3mo": ("centred 3-month mean of siod_std", "1"),
        "siod_phase": (f"SIOD phase: +1 / -1 beyond +/-{phase_threshold:g} SD, else 0", "1"),
        "siod_event": (
            (
                f"SIOD event: +1 / -1 while siod_std_3mo stays beyond +/-{event_threshold:g} SD "
                f"for at least {event_months} months, else 0"
            ),
            "1",
        ),
    }
    for name, (long_name, u) in attrs.items():
        if name in out:
            out[name].attrs.update(long_name=long_name, units=u)
    out.attrs.update(
        Conventions="CF-1.13",
        siod_west_box=BOX_TEXT["west"],
        siod_east_box=BOX_TEXT["east"],
        siod_box_mean=weighting,
        siod_reference_period=ref_text,
        siod_sd=round(sd_used, 4),
        references=CITATION,
    )
    print(
        f"SIOD: west {BOX_TEXT['west']} minus east {BOX_TEXT['east']}, {weighting}, "
        f"anomalies {ref_text}, SD {sd_used:.3f} deg C",
        file=sys.stderr,
    )
    if "time" in out.dims and ds is None:
        last = out.isel(time=-1)
        print(
            f"  latest {pd.Timestamp(last['time'].values):%Y-%m}: siod {float(last['siod']):+.2f} "
            f"deg C ({float(last['siod_std']):+.2f} SD), phase {int(last['siod_phase']):+d}",
            file=sys.stderr,
        )
    return out


if __name__ == "__main__":
    siod_index()
