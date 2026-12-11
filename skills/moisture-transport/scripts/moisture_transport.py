# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "numpy",
#   "weather-skills-core>=0.4.0",
#   "xarray",
# ]
# ///
"""Compute column-integrated moisture transport, water vapour and its divergence from pressure-level humidity and winds, integrating only down to the surface."""

from __future__ import annotations

import sys

import numpy as np
import xarray as xr
from weather_skills_core import Dataset, UsageError, weather_skill
from weather_skills_core.standard_dataset import names_for
from weather_skills_core.standard_utils import ensure_normalized_longitude
from weather_skills_core.units import dequantify_dataset, ureg

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

G = 9.80665  # m s-2, the IFS value
R_DRY = 287.05  # J kg-1 K-1
LAPSE = 0.0065  # K m-1, standard-atmosphere lapse rate
EARTH_RADIUS = 6371229.0  # m, the IFS value

# Names each role is looked for under, in order. --name ROLE=VAR overrides.
ROLE_NAMES = {
    "q": ("q", "specific_humidity", "hus", "humidity", "shum"),
    "u": ("u", "wind_u", "u_component_of_wind", "ua", "uwnd", "eastward_wind"),
    "v": ("v", "wind_v", "v_component_of_wind", "va", "vwnd", "northward_wind"),
    "sp": ("sp", "surface_pressure", "pressure_surface", "ps", "pres_sfc"),
    "msl": (
        "msl",
        "mean_sea_level_pressure",
        "pressure_reduced_to_mean_sea_level",
        "psl",
        "mslp",
        "prmsl",
    ),
    "t2m": ("t2m", "2m_temperature", "temperature_2m", "average_temperature_2m", "tas"),
    "orography": (
        "z_sfc",
        "geopotential_at_surface",
        "surface_geopotential",
        "orography",
        "orog",
        "zs",
    ),
}
# Orography names that hold geopotential (m2 s-2) rather than height (m) when unitless.
GEOPOTENTIAL_NAMES = frozenset({"z_sfc", "geopotential_at_surface", "surface_geopotential"})
FIELDS = ("viwve", "viwvn", "tcwv", "ivt", "vimd", "sp")
EXTRA_VERTICAL = ("isobaricInhPa", "pressure_level", "plev")
TIME_ATTRS = ("data_interval", "aggregation_period", "aggregation_completeness")


def _warn(message: str) -> None:
    print(f"WARNING: {message}", file=sys.stderr)


def _parse_names(pairs: list[str] | None) -> dict[str, str]:
    names: dict[str, str] = {}
    for pair in pairs or []:
        role, sep, var = pair.partition("=")
        role, var = role.strip(), var.strip()
        if not sep or not var or role not in ROLE_NAMES:
            raise UsageError(
                f"--name {pair!r}: expected ROLE=VAR with ROLE one of {', '.join(ROLE_NAMES)}."
            )
        names[role] = var
    return names


def _find(datasets: list[xr.Dataset], role: str, explicit: str | None) -> xr.DataArray | None:
    candidates = (explicit,) if explicit else ROLE_NAMES[role]
    for name in candidates:
        for item in datasets:
            if name in item.data_vars:
                return item[name]
    if explicit:
        available = sorted({n for item in datasets for n in item.data_vars})
        raise UsageError(f"--name {role}={explicit}: no such variable. Available: {available}.")
    return None


def _to_units(da: xr.DataArray, target: str, assume: str | None = None) -> xr.DataArray:
    """Convert ``da`` to ``target`` from its units attr (offset units such as degC included)."""
    units = da.attrs.get("units") or assume
    if not units:
        return da.astype("float64")
    try:
        zero = ureg.Quantity(0.0, units).to(target).magnitude
        one = ureg.Quantity(1.0, units).to(target).magnitude
    except Exception as exc:
        raise UsageError(f"{da.name}: units {units!r} do not convert to {target}.") from exc
    out = da.astype("float64") * (one - zero) + zero
    return out.assign_attrs(units=target)


def _vertical_dim(da: xr.DataArray) -> str | None:
    for name in (*names_for("vertical"), *EXTRA_VERTICAL):
        if name in da.dims:
            return name
    return None


def _levels_pa(coord: xr.DataArray) -> np.ndarray:
    units = str(coord.attrs.get("units", "")).strip()
    values = np.asarray(coord.values, dtype="float64")
    if not units:
        # Unlabelled levels: values above 2000 can only be Pa.
        return values if np.nanmax(values) > 2000 else values * 100.0
    try:
        return ureg.Quantity(values, units).to("Pa").magnitude
    except Exception as exc:
        raise UsageError(
            f"vertical coordinate {coord.name!r} has units {units!r}, not pressure; "
            "this skill integrates over pressure levels (hPa or Pa)."
        ) from exc


def integrate_to_surface(f: np.ndarray, p_pa: np.ndarray, sp_pa: np.ndarray) -> np.ndarray:
    """(1/g) ∫ f dp from the top level down to the surface pressure, levels on the last axis.

    ``p_pa`` is ascending. Layers wholly below the surface add nothing; in the layer that
    straddles it, f at the surface is interpolated linearly in pressure between the two
    levels (holding the upper value when the lower level has no data, as products that
    blank underground levels do). Where the surface lies below the lowest level, the
    lowest value is held down to the surface.
    """
    sp = np.asarray(sp_pa, dtype="float64")
    total = np.zeros(np.broadcast_shapes(f.shape[:-1], sp.shape))
    with np.errstate(invalid="ignore"):
        for i in range(len(p_pa) - 1):
            upper, lower_full = p_pa[i], p_pa[i + 1]
            lower = np.minimum(lower_full, sp)
            f_up = f[..., i]
            f_down = np.where(np.isfinite(f[..., i + 1]), f[..., i + 1], f_up)
            f_lower = f_up + (f_down - f_up) * (lower - upper) / (lower_full - upper)
            total += np.where(lower > upper, 0.5 * (f_up + f_lower) * (lower - upper), 0.0)
        total += np.where(sp > p_pa[-1], f[..., -1] * (sp - p_pa[-1]), 0.0)
    total = np.where(np.isfinite(sp), total, np.nan)
    return total / G


def _column(f: xr.DataArray, sp: xr.DataArray, vdim: str, p_pa: np.ndarray) -> xr.DataArray:
    if f.chunks:
        f = f.chunk({vdim: -1})
    return xr.apply_ufunc(
        lambda values, surface: integrate_to_surface(values, p_pa, surface),
        f,
        sp,
        input_core_dims=[[vdim], []],
        dask="parallelized",
        output_dtypes=[np.float64],
    )


def surface_pressure_from_msl(msl_pa, t2m_k, z_sfc):
    """Surface pressure (Pa) from sea-level pressure, 2 m temperature and surface geopotential.

    Inverts the hypsometric sea-level reduction, with the mean temperature of the column
    between the surface and sea level taken as t2m + LAPSE * height / 2.
    """
    t_mean = t2m_k + 0.5 * LAPSE * z_sfc / G
    return msl_pa * np.exp(-z_sfc / (R_DRY * t_mean))


def _geopotential(orog: xr.DataArray) -> xr.DataArray:
    for dim in ("time", "step", "number", "init_time", "valid_time"):
        if dim in orog.dims:
            orog = orog.isel({dim: 0}, drop=True)
    units = orog.attrs.get("units")
    if units:
        try:
            return _to_units(orog, "m2 s-2")
        except UsageError:
            return _to_units(orog, "m") * G
    if orog.name in GEOPOTENTIAL_NAMES:
        return orog.astype("float64")
    return orog.astype("float64") * G


def _onto_grid(da: xr.DataArray, ref: xr.DataArray, label: str) -> xr.DataArray:
    """Put ``da`` on ``ref``'s lat/lon values when they agree to 1e-6 degrees."""
    for dim in (*names_for("lat"), *names_for("lon")):
        if dim not in da.dims or dim not in ref.dims:
            continue
        if da.sizes[dim] == ref.sizes[dim] and np.allclose(da[dim], ref[dim], atol=1e-6):
            da = da.assign_coords({dim: ref[dim].values})
            continue
        da = da.reindex({dim: ref[dim].values}, method="nearest", tolerance=1e-6)
        if bool(da.isnull().all()):
            raise UsageError(
                f"{label} is on a different {dim} grid from the humidity; regrid it first "
                "(coarsen or downscale --reference-grid)."
            )
    return da


def _surface_pressure(found, mode, q):
    if mode == "none":
        return None, "none"
    if mode in ("auto", "sp") and found.get("sp") is not None:
        return _to_units(found["sp"], "Pa", assume="Pa"), "sp"
    if mode == "sp":
        raise UsageError("--surface sp: no surface-pressure variable in the inputs.")
    missing = [r for r in ("msl", "t2m", "orography") if found.get(r) is None]
    if missing:
        raise UsageError(
            "no surface pressure in the inputs and cannot derive it: missing "
            f"{', '.join(missing)}. Add sp, or msl + t2m + orography (e.g. -v sp, or "
            "-v msl -v t2m -v orog), or pass --surface none to integrate every level "
            "(wrong over high ground)."
        )
    msl = _to_units(found["msl"], "Pa", assume="Pa")
    t2m = found["t2m"]
    if not t2m.attrs.get("units"):
        t2m = t2m.assign_attrs(units="degC" if float(t2m.max()) < 150 else "K")
    t2m = _to_units(t2m, "K")
    z_sfc = _onto_grid(_geopotential(found["orography"]), q, "orography")
    sp = surface_pressure_from_msl(msl, t2m, z_sfc)
    return sp.assign_attrs(units="Pa"), "msl"


def divergence(qu: xr.DataArray, qv: xr.DataArray, lat_dim: str, lon_dim: str) -> xr.DataArray:
    """Horizontal divergence on the sphere, centred differences (one-sided at the edges)."""
    lat = np.deg2rad(qu[lat_dim])
    coslat = np.cos(lat)
    per_radian = 180.0 / np.pi
    d_lon = qu.sortby(lon_dim).differentiate(lon_dim) * per_radian
    d_lat = (qv * coslat).sortby(lat_dim).differentiate(lat_dim) * per_radian
    div = (d_lon + d_lat) / (EARTH_RADIUS * coslat)
    return div.where(np.abs(qu[lat_dim]) < 89.9)


@weather_skill(name="moisture-transport", version=_SKILL_VERSION)
@weather_skill.argument("-i", "--input", type=Dataset("any"), action="append", required=True)
@weather_skill.argument(
    "--field",
    action="append",
    choices=["viwve", "viwvn", "tcwv", "ivt", "vimd", "sp"],
    help="Output field; repeat for several. Default: all the inputs allow except vimd and sp.",
)
@weather_skill.argument(
    "--surface",
    choices=["auto", "sp", "msl", "none"],
    default="auto",
    help="Where the column ends: auto, sp, msl (derived from msl, t2m, orography) or none.",
)
@weather_skill.argument(
    "--name",
    action="append",
    metavar="ROLE=VAR",
    help="Variable for a role (q, u, v, sp, msl, t2m, orography); repeat for several.",
)
def moisture_transport(ds, field, surface, name, **kwargs):
    """Compute column-integrated moisture transport, water vapour and its divergence from pressure-level humidity and winds, integrating only down to the surface."""
    datasets = [
        dequantify_dataset(ensure_normalized_longitude(item))
        for item in (ds if isinstance(ds, list) else [ds])
    ]
    explicit = _parse_names(name)
    found = {role: _find(datasets, role, explicit.get(role)) for role in ROLE_NAMES}

    q = found["q"]
    if q is None:
        raise UsageError(
            f"no specific humidity found (looked for {', '.join(ROLE_NAMES['q'])}); "
            "pass --name q=VAR."
        )
    vdim = _vertical_dim(q)
    if vdim is None or q.sizes[vdim] < 2:
        raise UsageError("specific humidity needs a pressure-level dim with at least two levels.")
    q = _to_units(q, "kg kg-1", assume="kg kg-1")

    fields = list(dict.fromkeys(field)) if field else None
    if fields is None:
        fields = ["tcwv"]
        if found["u"] is not None:
            fields.insert(0, "viwve")
        if found["v"] is not None:
            fields.insert(1 if found["u"] is not None else 0, "viwvn")
        if found["u"] is not None and found["v"] is not None:
            fields.append("ivt")
    need_u = any(f in fields for f in ("viwve", "ivt", "vimd"))
    need_v = any(f in fields for f in ("viwvn", "ivt", "vimd"))
    for role, needed in (("u", need_u), ("v", need_v)):
        if needed and found[role] is None:
            raise UsageError(
                f"--field {', '.join(fields)} needs the {role} wind; none found "
                f"(looked for {', '.join(ROLE_NAMES[role])}). Pass --name {role}=VAR."
            )

    winds = {}
    for role, needed in (("u", need_u), ("v", need_v)):
        if needed:
            winds[role] = _onto_grid(_to_units(found[role], "m s-1", assume="m s-1"), q, role)

    sp, surface_used = _surface_pressure(found, surface, q)
    if sp is not None:
        sp = _onto_grid(sp, q, "surface pressure")
    else:
        _warn(
            "--surface none: integrating every level, including levels below the ground; "
            "the columns are too large over high terrain."
        )

    arrays = [q, *winds.values()] + ([sp] if sp is not None else [])
    aligned = xr.align(*arrays, join="inner")
    if any(a.size == 0 for a in aligned):
        raise UsageError("humidity, winds and surface fields share no times, steps or cells.")
    q = aligned[0]
    for k, role in enumerate(winds, start=1):
        winds[role] = aligned[k]
    if sp is not None:
        sp = aligned[-1]

    # Levels ascending in pressure; drop levels no variable has data on (ECMWF S2S has no
    # humidity above 200 hPa), so the column tops out at the highest level with data.
    order = np.argsort(_levels_pa(q[vdim]))
    q = q.isel({vdim: order})
    winds = {role: w.sel({vdim: q[vdim]}) for role, w in winds.items()}
    others = [d for d in q.dims if d != vdim]
    keep = q.notnull().any(others)
    for w in winds.values():
        keep = keep & w.notnull().any([d for d in w.dims if d != vdim])
    keep = keep.values
    if not keep.all():
        _warn(f"dropping {vdim} levels with no data: {q[vdim].values[~keep].tolist()}.")
        q = q.isel({vdim: keep})
        winds = {role: w.isel({vdim: keep}) for role, w in winds.items()}
    if q.sizes[vdim] < 2:
        raise UsageError("fewer than two pressure levels with data; nothing to integrate.")
    p_pa = _levels_pa(q[vdim])
    if sp is None:
        sp = xr.full_like(q.isel({vdim: -1}, drop=True), p_pa[-1])

    out = xr.Dataset()
    column_u = _column(q * winds["u"], sp, vdim, p_pa) if need_u else None
    column_v = _column(q * winds["v"], sp, vdim, p_pa) if need_v else None
    for name_ in fields:
        if name_ == "viwve":
            out[name_] = column_u.assign_attrs(
                units="kg m-1 s-1",
                standard_name="eastward_atmosphere_water_vapor_transport_across_unit_distance",
                long_name="vertical integral of eastward water vapour flux",
            )
        elif name_ == "viwvn":
            out[name_] = column_v.assign_attrs(
                units="kg m-1 s-1",
                standard_name="northward_atmosphere_water_vapor_transport_across_unit_distance",
                long_name="vertical integral of northward water vapour flux",
            )
        elif name_ == "tcwv":
            out[name_] = _column(q, sp, vdim, p_pa).assign_attrs(
                units="kg m-2",
                standard_name="atmosphere_mass_content_of_water_vapor",
                long_name="total column water vapour (precipitable water, mm)",
            )
        elif name_ == "ivt":
            out[name_] = np.hypot(column_u, column_v).assign_attrs(
                units="kg m-1 s-1",
                long_name="integrated water vapour transport magnitude",
            )
        elif name_ == "vimd":
            lat_dim = next((d for d in names_for("lat") if d in q.dims), None)
            lon_dim = next((d for d in names_for("lon") if d in q.dims), None)
            if lat_dim is None or lon_dim is None or q.sizes[lat_dim] < 2 or q.sizes[lon_dim] < 2:
                raise UsageError("--field vimd needs a lat/lon grid at least 2 cells each way.")
            out[name_] = divergence(column_u, column_v, lat_dim, lon_dim).assign_attrs(
                units="kg m-2 s-1",
                long_name="vertical integral of divergence of moisture flux",
                comment="positive is divergence; -vimd * 86400 is moisture convergence in mm day-1",
            )
        elif name_ == "sp":
            out[name_] = sp.assign_attrs(
                units="Pa",
                standard_name="surface_air_pressure",
                long_name="surface pressure the column ends at",
            )
    for var in out.data_vars:
        for key in TIME_ATTRS:
            if key in q.attrs:
                out[var].attrs[key] = q.attrs[key]

    levels = ", ".join(f"{p / 100:g}" for p in p_pa)
    out.attrs["moisture_transport_levels_hPa"] = levels
    out.attrs["moisture_transport_surface"] = {
        "sp": "surface pressure from the input",
        "msl": "surface pressure derived from msl, t2m and orography (hypsometric)",
        "none": "no surface cut-off: every level integrated",
    }[surface_used]
    out.attrs["moisture_transport_method"] = (
        "(1/g) * integral over pressure from the top level to the surface, trapezoidal; "
        "the layer straddling the surface interpolated to it, the lowest level held down "
        "to the surface where it lies below that level"
    )
    return out


if __name__ == "__main__":
    moisture_transport()
