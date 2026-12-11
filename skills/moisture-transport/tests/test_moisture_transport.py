"""Tests for moisture-transport: surface-aware column integrals of q, q*u and q*v."""

from __future__ import annotations

import numpy as np
import pytest
import xarray as xr
from conftest import load_skill, run_skill, write_zarr

G = 9.80665
LEVELS = [100.0, 200.0, 300.0, 500.0, 700.0, 850.0, 925.0, 1000.0]


@pytest.fixture(scope="module")
def mod():
    return load_skill("moisture-transport", "moisture_transport")


def _levels_ds(q=0.01, u=5.0, v=-2.0, lats=(0.0, 1.0), lons=(30.0, 31.0, 32.0), levels=LEVELS):
    """q, u, v constant on pressure levels (hPa), 2 times."""
    times = np.array(["2026-10-01T00", "2026-10-01T12"], dtype="datetime64[ns]")
    shape = (len(times), len(levels), len(lats), len(lons))
    dims = ("time", "level", "latitude", "longitude")
    ds = xr.Dataset(
        {
            "specific_humidity": (dims, np.full(shape, q)),
            "wind_u": (dims, np.full(shape, u)),
            "wind_v": (dims, np.full(shape, v)),
        },
        coords={"time": times, "level": levels, "latitude": list(lats), "longitude": list(lons)},
    )
    ds["specific_humidity"].attrs["units"] = "kg kg-1"
    ds["wind_u"].attrs["units"] = "m s-1"
    ds["wind_v"].attrs["units"] = "m s-1"
    ds["level"].attrs["units"] = "hPa"
    ds["latitude"].attrs.update(standard_name="latitude", units="degrees_north")
    ds["longitude"].attrs.update(standard_name="longitude", units="degrees_east")
    return ds


def _surface(ds, sp_hpa):
    sp = xr.full_like(ds["wind_u"].isel(level=0, drop=True), sp_hpa)
    return sp.assign_attrs(units="hPa")


def test_integral_cuts_at_surface(mod):
    p = np.array(LEVELS) * 100
    f = np.ones((3, len(p)))
    sp = np.array([100000.0, 80000.0, 101325.0])
    got = mod.integrate_to_surface(f, p, sp)
    expected = (sp - p[0]) / G  # constant profile: top level to the surface
    np.testing.assert_allclose(got, expected)


def test_straddling_layer_is_exact_for_linear_profile(mod):
    p = np.array(LEVELS) * 100
    f = p[None, :] / 1e5  # linear in p, so the trapezoid is exact
    sp = np.array([87000.0])
    got = mod.integrate_to_surface(f, p, sp)
    expected = (sp**2 - p[0] ** 2) / 2 / 1e5 / G
    np.testing.assert_allclose(got, expected)


def test_underground_nan_is_ignored(mod):
    p = np.array(LEVELS) * 100
    f = np.ones((1, len(p)))
    f[0, -2:] = np.nan  # 925 and 1000 hPa blanked below an 880 hPa surface
    got = mod.integrate_to_surface(f, p, np.array([88000.0]))
    np.testing.assert_allclose(got, (88000.0 - p[0]) / G)


def test_skill_with_surface_pressure(mod, tmp_path):
    ds = _levels_ds()
    sp = _surface(ds, 1000.0)
    sp.loc[{"latitude": 1.0, "longitude": 31.0}] = 700.0  # a highland cell
    ds["pressure_surface"] = sp
    out = run_skill(
        mod.moisture_transport,
        "-i",
        str(write_zarr(ds, tmp_path / "in.zarr")),
        "-o",
        str(tmp_path / "out.zarr"),
    )
    assert list(out.data_vars) == ["viwve", "viwvn", "tcwv", "ivt"]
    column = (sp.values * 100 - 10000.0) / G
    np.testing.assert_allclose(out["tcwv"].values, 0.01 * column)
    np.testing.assert_allclose(out["viwve"].values, 0.05 * column)
    np.testing.assert_allclose(out["viwvn"].values, -0.02 * column)
    np.testing.assert_allclose(out["ivt"].values, np.hypot(0.05, 0.02) * column)
    assert out["viwve"].attrs["units"] == "kg m-1 s-1"
    assert out.attrs["moisture_transport_surface"].startswith("surface pressure from")

    # Without the cut-off the highland column runs through 300 hPa of ground.
    flat = run_skill(
        mod.moisture_transport,
        "-i",
        str(tmp_path / "in.zarr"),
        "-o",
        str(tmp_path / "flat.zarr"),
        "--surface",
        "none",
        "--field",
        "tcwv",
    )
    high = {"latitude": 1.0, "longitude": 31.0}
    assert float(flat["tcwv"].isel(time=0).sel(high)) > 1.4 * float(
        out["tcwv"].isel(time=0).sel(high)
    )


def test_surface_pressure_from_msl(mod, tmp_path):
    ds = _levels_ds()
    msl = _surface(ds, 1013.25)
    ds["msl"] = msl
    ds["t2m"] = xr.full_like(msl, 15.0).assign_attrs(units="degC")
    orog = xr.DataArray(
        [[0.0, 1500.0, 2500.0], [0.0, 0.0, 800.0]],
        dims=("latitude", "longitude"),
        coords={"latitude": ds.latitude, "longitude": ds.longitude},
        attrs={"units": "m"},
    )
    ds["orog"] = orog
    out = run_skill(
        mod.moisture_transport,
        "-i",
        str(write_zarr(ds, tmp_path / "in.zarr")),
        "-o",
        str(tmp_path / "out.zarr"),
        "--field",
        "sp",
        "--field",
        "tcwv",
    )
    z = orog.values * G
    expected = 101325.0 * np.exp(-z / (287.05 * (288.15 + 0.5 * 0.0065 * orog.values)))
    np.testing.assert_allclose(out["sp"].isel(time=0).values, expected)
    np.testing.assert_allclose(out["tcwv"].isel(time=0).values, 0.01 * (expected - 10000) / G)
    assert "derived" in out.attrs["moisture_transport_surface"]

    # Orography as surface geopotential gives the same surface pressure.
    ds2 = ds.drop_vars("orog")
    ds2["geopotential_at_surface"] = (orog * G).assign_attrs(units="m2 s-2")
    out2 = run_skill(
        mod.moisture_transport,
        "-i",
        str(write_zarr(ds2, tmp_path / "in2.zarr")),
        "-o",
        str(tmp_path / "out2.zarr"),
        "--field",
        "sp",
    )
    np.testing.assert_allclose(out2["sp"].values, out["sp"].values)


def test_separate_inputs_and_units(mod, tmp_path):
    ds = _levels_ds()
    levels = ds[["specific_humidity", "wind_u"]]
    levels["specific_humidity"] = (levels["specific_humidity"] * 1000).assign_attrs(units="g kg-1")
    surface = xr.Dataset({"sp": _surface(ds, 900.0)})
    out = run_skill(
        mod.moisture_transport,
        "-i",
        str(write_zarr(levels, tmp_path / "levels.zarr")),
        "-i",
        str(write_zarr(surface, tmp_path / "sfc.zarr")),
        "-o",
        str(tmp_path / "out.zarr"),
    )
    assert list(out.data_vars) == ["viwve", "tcwv"]  # no v wind, so no viwvn or ivt
    np.testing.assert_allclose(out["viwve"].values, 0.05 * (90000 - 10000) / G)


def test_forecast_dims_and_empty_top_level(mod, tmp_path, capsys):
    ds = _levels_ds()
    ds = ds.expand_dims(number=[0, 1]).rename(time="step")
    ds = ds.assign_coords(step=[np.timedelta64(0, "h"), np.timedelta64(12, "h")])
    ds = ds.assign_coords(time=np.datetime64("2026-10-01", "ns"))
    ds["specific_humidity"] = ds["specific_humidity"].where(ds.level > 100)
    ds["sp"] = _surface(ds, 1000.0).assign_attrs(units="hPa")
    out = run_skill(
        mod.moisture_transport,
        "-i",
        str(write_zarr(ds, tmp_path / "in.zarr")),
        "-o",
        str(tmp_path / "out.zarr"),
        "--field",
        "tcwv",
    )
    assert set(out["tcwv"].dims) == {"number", "step", "latitude", "longitude"}
    np.testing.assert_allclose(out["tcwv"].values, 0.01 * (100000 - 20000) / G)
    assert "dropping level levels with no data: [100.0]" in capsys.readouterr().err
    assert out.attrs["moisture_transport_levels_hPa"].startswith("200")


def test_divergence_of_uniform_northward_flux(mod, tmp_path):
    lats = np.arange(-20.0, 21.0, 1.0)
    lons = np.arange(20.0, 26.0, 1.0)
    ds = _levels_ds(u=0.0, v=10.0, lats=lats, lons=lons)
    ds["sp"] = _surface(ds, 1000.0)
    out = run_skill(
        mod.moisture_transport,
        "-i",
        str(write_zarr(ds, tmp_path / "in.zarr")),
        "-o",
        str(tmp_path / "out.zarr"),
        "--field",
        "vimd",
        "--field",
        "viwvn",
    )
    qv = out["viwvn"].isel(time=0)
    expected = -qv * np.tan(np.deg2rad(qv.latitude)) / 6371229.0
    inner = {"latitude": slice(-19, 19)}
    np.testing.assert_allclose(
        out["vimd"].isel(time=0).sel(inner), expected.sel(inner), rtol=1e-3, atol=1e-12
    )


def test_missing_surface_exits_2(mod, tmp_path):
    path = str(write_zarr(_levels_ds(), tmp_path / "in.zarr"))
    with pytest.raises(SystemExit) as exc:
        run_skill(mod.moisture_transport, "-i", path, "-o", str(tmp_path / "o.zarr"))
    assert exc.value.code == 2


def test_name_override_and_bad_name(mod, tmp_path):
    ds = _levels_ds().rename(specific_humidity="hum_custom")
    ds["sp"] = _surface(ds, 1000.0)
    path = str(write_zarr(ds, tmp_path / "in.zarr"))
    out = run_skill(
        mod.moisture_transport,
        "-i",
        path,
        "-o",
        str(tmp_path / "o.zarr"),
        "--name",
        "q=hum_custom",
        "--field",
        "tcwv",
    )
    np.testing.assert_allclose(out["tcwv"].values, 0.01 * 90000 / G)
    with pytest.raises(SystemExit) as exc:
        run_skill(
            mod.moisture_transport, "-i", path, "-o", str(tmp_path / "x.zarr"), "--name", "rh=x"
        )
    assert exc.value.code == 2
