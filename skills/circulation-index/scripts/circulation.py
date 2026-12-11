# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "cftime",
#   "numpy",
#   "pandas",
#   "xarray",
#   "zarr",
# ]
# ///
"""Compute the Botswana High and Angola Low indices from a gridded geopotential height Zarr."""

from __future__ import annotations

import re
import sys

from weather_skills_core import Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

G0 = 9.80665  # m s-2, standard gravity: geopotential (m2 s-2) -> geopotential height (m)

# Botswana High: 500 hPa height averaged over 19-23S, 16-21E (Driver and Reason 2017).
BOTSWANA_BOX = (-19.0, 16.0, -23.0, 21.0)  # N, W, S, E
# Angola Low: mean 850 hPa height inside the lowest 5% of the DJF-mean 850 hPa height in
# 0-35S, 5-55E (Munday and Washington 2017).
ANGOLA_DOMAIN = (0.0, 5.0, -35.0, 55.0)
INDICES = {
    "botswana-high": ("botswana_high", 500.0),
    "angola-low": ("angola_low", 850.0),
}
LEVEL_DIMS = ("level", "pressure_level", "plev", "isobaricInhPa", "vertical", "lev")
GRID_DIMS = ("latitude", "longitude")


def _level_dim(da):
    for dim in da.dims:
        if dim in GRID_DIMS or dim not in da.coords:
            continue
        units = str(da[dim].attrs.get("units", "")).lower()
        if dim in LEVEL_DIMS or units in ("hpa", "pa", "mbar", "millibar"):
            return dim
    return None


def _level_hpa(coord):
    """Level coordinate values in hPa."""
    values = coord.values.astype("float64")
    return values / 100.0 if str(coord.attrs.get("units", "")).lower() == "pa" else values


def _to_height(da, name):
    from weather_skills_core.units import ureg

    units = str(da.attrs.get("units", "")).strip()
    if units.lower() == "gpm":
        units = "m"
    try:
        unit = ureg.Unit(units) if units else None
    except (ValueError, AttributeError):  # pint parse errors subclass these
        unit = None
    if unit is not None and unit.dimensionality == ureg.Unit("m").dimensionality:
        factor = ureg.Quantity(1.0, unit).to("m").magnitude
        out = da * factor
    elif unit is not None and unit.dimensionality == ureg.Unit("m2 s-2").dimensionality:
        out = da * (ureg.Quantity(1.0, unit).to("m2 s-2").magnitude / G0)
    else:
        raise UsageError(
            f"{name} has units {units!r}; expected geopotential height (m, gpm) or "
            "geopotential (m2 s-2)."
        )
    return out.astype("float32")


def height_at(ds, level: float, variable: str | None):
    """Geopotential height (m) at ``level`` hPa, from a level dim or a *_<level>hpa name."""
    names = [variable] if variable else list(ds.data_vars)
    if variable and variable not in ds:
        raise UsageError(f"-v {variable} is not in the input; it has {', '.join(ds.data_vars)}.")
    seen = []
    for name in names:
        da = ds[name]
        if not set(GRID_DIMS) <= set(da.dims):
            continue
        dim = _level_dim(da)
        if dim is not None:
            levels = _level_hpa(da[dim])
            seen.append(f"{name} ({', '.join(f'{x:g}' for x in levels)} hPa)")
            hit = [i for i, x in enumerate(levels) if abs(x - level) < 0.01]
            if hit:
                return _to_height(da.isel({dim: hit[0]}, drop=True), name)
            continue
        match = re.search(r"_(\d+)hpa$", name, flags=re.IGNORECASE)
        if match:
            seen.append(name)
            if float(match.group(1)) == level:
                return _to_height(da, name)
        elif variable:  # a single-level field named explicitly: trust the caller
            return _to_height(da, name)
    raise UsageError(
        f"no geopotential or geopotential height at {level:g} hPa in the input "
        f"(pressure-level fields seen: {', '.join(seen) or 'none'})."
    )


def _lon180(lon):
    return ((lon + 180.0) % 360.0) - 180.0


def box_mask(da, box):
    """Boolean (latitude, longitude) mask of cell centres inside an N/W/S/E box."""
    north, west, south, east = box
    lat = da["latitude"]
    lon = _lon180(da["longitude"])
    mask = (lat >= south) & (lat <= north) & (lon >= west) & (lon <= east)
    if not bool(mask.any()):
        raise UsageError(
            f"the grid has no cells in {north}/{west}/{south}/{east}; fetch a region covering "
            f"{abs(south):g}S-{abs(north):g}{'S' if north <= 0 else 'N'}, {west:g}-{east:g}E."
        )
    return mask


def masked_mean(da, mask):
    return da.where(mask).mean(GRID_DIMS, skipna=True)


def angola_low_mask(z850, percentile: float):
    """Lowest ``percentile`` % of the DJF-mean 850 hPa height inside ANGOLA_DOMAIN."""
    import numpy as np

    field = z850
    if "time" in field.dims:
        months = field["time"].dt.month
        djf = field.where(months.isin([12, 1, 2]), drop=True)
        if djf.sizes["time"] == 0:
            print(
                "WARNING: the mask source has no December-February days; the Angola Low mask "
                "uses its mean over all times instead.",
                file=sys.stderr,
            )
            djf = field
        field = djf
    other = [d for d in field.dims if d not in GRID_DIMS]
    mean = field.mean(other) if other else field
    domain = box_mask(mean, ANGOLA_DOMAIN)
    values = mean.where(domain).values
    threshold = np.nanpercentile(values, percentile)
    return (mean <= threshold) & domain


def _regrid_mask(mask, target):
    """Put a boolean mask from another grid onto ``target``'s cells (nearest cell centre)."""
    same = mask.sizes == {k: target.sizes[k] for k in GRID_DIMS} and bool(
        (mask["latitude"].values == target["latitude"].values).all()
        and (mask["longitude"].values == target["longitude"].values).all()
    )
    if same:
        return mask
    import numpy as np

    m = (
        mask.assign_coords(longitude=_lon180(mask["longitude"]))
        .sortby("longitude")
        .sortby("latitude")
    )
    spacing = max(
        float(np.abs(np.diff(m["latitude"].values)).max(initial=0.0)),
        float(np.abs(np.diff(m["longitude"].values)).max(initial=0.0)),
    )
    out = m.reindex(
        latitude=target["latitude"].values,
        longitude=_lon180(target["longitude"]).values,
        method="nearest",
        tolerance=spacing,
        fill_value=False,
    )
    return out.assign_coords(latitude=target["latitude"], longitude=target["longitude"])


def _noleap_doy(times):
    """Day of year 1-365 with Feb 29 folded onto Feb 28."""
    import numpy as np
    import pandas as pd

    t = pd.DatetimeIndex(np.asarray(times).ravel())
    doy = t.day_of_year.values - ((t.is_leap_year) & (t.month > 2)).astype(int)
    doy[(t.month == 2) & (t.day == 29)] = 59
    return doy.reshape(np.shape(times))


def daily_climatology(series, years, window: int):
    """Mean and standard deviation for each day of year, pooling +-window/2 days."""
    import numpy as np
    import pandas as pd

    other = [d for d in series.dims if d != "time"]
    if other:
        series = series.mean(other)
    daily = series.resample(time="1D").mean().dropna("time")
    t = pd.DatetimeIndex(daily["time"].values)
    if years is not None:
        keep = (t.year >= years[0]) & (t.year <= years[1])
        daily, t = daily.isel(time=keep), t[keep]
    if daily.sizes["time"] == 0:
        raise UsageError("the reference has no days in --reference-years.")
    doy = _noleap_doy(t.values)
    values = daily.values
    half = window // 2
    mean = np.full(365, np.nan)
    std = np.full(365, np.nan)
    for d in range(1, 366):
        dist = np.abs(doy - d)
        dist = np.minimum(dist, 365 - dist)
        sample = values[dist <= half]
        if sample.size >= 2:
            mean[d - 1] = sample.mean()
            std[d - 1] = sample.std(ddof=1)
    return mean, std, (int(t.year.min()), int(t.year.max()))


def _valid_times(da):
    """Valid time of every value: time, or time + step for forecasts."""
    if "step" in da.dims:
        return (da["time"] + da["step"]).broadcast_like(da)
    return da["time"].broadcast_like(da)


def _anomaly(index, mean, std):
    import numpy as np

    doy = _noleap_doy(_valid_times(index).values)
    clim = index.copy(data=mean[doy - 1].astype("float32"))
    sd = index.copy(data=std[doy - 1].astype("float32"))
    anom = index - clim
    with np.errstate(invalid="ignore", divide="ignore"):
        z = anom / sd
    return anom, z


def _parse_years(text):
    if text is None:
        return None
    match = re.fullmatch(r"(\d{4})-(\d{4})", text.strip())
    if not match or int(match.group(1)) > int(match.group(2)):
        raise UsageError(f"--reference-years must be YYYY-YYYY, got {text!r}.")
    return int(match.group(1)), int(match.group(2))


@weather_skill(name="circulation-index", version=_SKILL_VERSION)
@weather_skill.argument("-i", "--input", type=Dataset("spatial"), required=True)
@weather_skill.argument(
    "-v",
    "--variable",
    help="Height or geopotential variable to use. Default: found from units and level.",
)
@weather_skill.argument(
    "--index",
    action="append",
    choices=["botswana-high", "angola-low"],
    help="Index to compute; repeat for both. Default: both.",
)
@weather_skill.argument(
    "--reference",
    type=Dataset("spatial"),
    help="Multi-year Zarr of the same field: daily climatology for anomalies and the Angola Low mask.",
)
@weather_skill.argument(
    "--reference-years",
    help="Climatology years in --reference, YYYY-YYYY. Default: every year in it.",
)
@weather_skill.argument(
    "--window-days",
    type=int,
    default=31,
    help="Days pooled around each day of year for the climatology. Default: 31.",
)
@weather_skill.argument(
    "--mask-percentile",
    type=float,
    default=5.0,
    help="Angola Low mask: lowest N %% of DJF-mean 850 hPa height. Default: 5.",
)
def circulation_index(
    ds,
    variable,
    index,
    reference,
    reference_years,
    window_days,
    mask_percentile,
    **kwargs,
):
    """Compute the Botswana High and Angola Low indices from a gridded geopotential height Zarr."""
    import numpy as np
    import xarray as xr
    from weather_skills_core.units import dequantify_dataset

    ds = dequantify_dataset(ds)
    if reference is not None:
        reference = dequantify_dataset(reference)
    wanted = list(dict.fromkeys(index)) if index else list(INDICES)
    if window_days < 1:
        raise UsageError("--window-days must be >= 1.")
    if not 0 < mask_percentile < 100:
        raise UsageError("--mask-percentile must be between 0 and 100.")
    years = _parse_years(reference_years)
    if years is not None and reference is None:
        raise UsageError("--reference-years needs --reference.")
    if reference is not None and "time" not in reference.dims:
        raise UsageError("--reference needs a time dimension (a multi-year daily record).")

    out = {}
    coords = {}
    attrs = {}
    for key in wanted:
        name, level = INDICES[key]
        z = height_at(ds, level, variable)
        ref_z = height_at(reference, level, variable) if reference is not None else None
        if key == "botswana-high":
            mask = box_mask(z, BOTSWANA_BOX)
            series = masked_mean(z, mask)
            ref_series = (
                masked_mean(ref_z, box_mask(ref_z, BOTSWANA_BOX)) if ref_z is not None else None
            )
            long_name = "Botswana High index: 500 hPa geopotential height, mean over 19-23S 16-21E"
            method = "Driver and Reason (2017)"
        else:
            source = ref_z if ref_z is not None else z
            ref_mask = angola_low_mask(source, mask_percentile)
            mask = _regrid_mask(ref_mask, z)
            if not bool(mask.any()):
                raise UsageError("the Angola Low mask has no cells on the input grid.")
            series = masked_mean(z, mask)
            ref_series = masked_mean(ref_z, ref_mask) if ref_z is not None else None
            long_name = (
                f"Angola Low index: mean 850 hPa geopotential height in the lowest "
                f"{mask_percentile:g}% of the DJF-mean 850 hPa height over 0-35S 5-55E"
            )
            method = "Munday and Washington (2017)"
            coords["angola_low_mask"] = mask.astype("int8").assign_attrs(
                long_name="cells averaged for the Angola Low index (1 = inside)",
                mask_source="--reference" if ref_z is not None else "input",
                cells=int(mask.sum()),
            )
        series = series.astype("float32").assign_attrs(
            units="m", long_name=long_name, method=method, level_hpa=level
        )
        out[name] = series
        if ref_series is not None:
            if "time" not in series.dims:
                raise UsageError("anomalies need a time dimension in the input.")
            mean, std, span = daily_climatology(ref_series, years, window_days)
            anom, zscore = _anomaly(series, mean, std)
            out[f"{name}_anomaly"] = anom.astype("float32").assign_attrs(
                units="m",
                long_name=f"{name.replace('_', ' ')} index minus its daily climatology",
                reference_years=f"{span[0]}-{span[1]}",
                window_days=window_days,
            )
            out[f"{name}_std"] = zscore.astype("float32").assign_attrs(
                units="1",
                long_name=f"{name.replace('_', ' ')} index anomaly divided by its daily standard deviation",
                reference_years=f"{span[0]}-{span[1]}",
                window_days=window_days,
            )
            attrs["reference_years"] = f"{span[0]}-{span[1]}"
            if np.isnan(anom.values).all():
                print(
                    f"WARNING: {name} anomalies are all NaN; the reference has no days within "
                    f"{window_days // 2} days of the input's calendar days.",
                    file=sys.stderr,
                )

    result = xr.Dataset(out)
    for cname, mask in coords.items():
        result[cname] = mask.drop_vars([c for c in mask.coords if c not in GRID_DIMS])
    result.attrs.update(
        title="Southern African circulation indices",
        references=(
            "Driver, P. and Reason, C. J. C. (2017), Int. J. Climatol. 37: 570-581; "
            "Munday, C. and Washington, R. (2017), J. Geophys. Res. "
            "Atmos. 122: 861-877, doi:10.1002/2016JD025736."
        ),
        **attrs,
    )
    return result


if __name__ == "__main__":
    circulation_index()
