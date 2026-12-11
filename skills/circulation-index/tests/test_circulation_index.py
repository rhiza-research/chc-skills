"""Tests for circulation-index on synthetic geopotential fields."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, run_skill, write_zarr

G0 = 9.80665


@pytest.fixture
def mod():
    return load_skill("circulation-index", "circulation")


def _grid(res=1.0):
    lat = np.arange(-40.0, 0.0 + res / 2, res)
    lon = np.arange(0.0, 60.0 + res / 2, res)
    return lat, lon


def _z500(lat, lon):
    """5800 m plus latitude, so a box mean is 5800 + the mean latitude of its cells."""
    return 5800.0 + lat[:, None] + 0.0 * lon[None, :]


def _z850(lat, lon, centre=(-14.0, 20.0)):
    """1500 m plus distance from the low's centre: the lowest cells form a disc around it."""
    d = np.hypot(lat[:, None] - centre[0], lon[None, :] - centre[1])
    return 1500.0 + d


def _levels_ds(times, lat, lon, z850=None, as_geopotential=True):
    z850 = _z850(lat, lon) if z850 is None else z850
    stack = np.stack([z850, _z500(lat, lon)])  # level, lat, lon
    data = np.broadcast_to(stack, (len(times), 2, lat.size, lon.size)).copy()
    units = "m2 s-2" if as_geopotential else "m"
    if as_geopotential:
        data = data * G0
    name = "geopotential" if as_geopotential else "geopotential_height"
    ds = xr.Dataset(
        {
            name: (
                ("time", "level", "latitude", "longitude"),
                data.astype("float32"),
                {"units": units},
            )
        },
        coords={
            "time": pd.DatetimeIndex(times).values,
            "level": ("level", [850, 500], {"units": "hPa"}),
            "latitude": lat,
            "longitude": lon,
        },
    )
    return ds


def test_botswana_high_box_mean_and_geopotential_units(mod, tmp_path):
    lat, lon = _grid()
    src = write_zarr(
        _levels_ds(pd.date_range("2026-01-01", periods=3), lat, lon), tmp_path / "z.zarr"
    )
    out = tmp_path / "o.zarr"
    run_skill(mod.circulation_index, "-i", str(src), "--index", "botswana-high", "-o", str(out))
    ds = xr.open_zarr(out)
    # Cells at 19..23S: mean latitude -21.
    np.testing.assert_allclose(ds["botswana_high"].values, 5779.0, atol=1e-2)
    assert ds["botswana_high"].attrs["units"] == "m"
    assert "angola_low" not in ds


def test_angola_low_mask_is_lowest_percent_near_centre(mod, tmp_path):
    lat, lon = _grid()
    src = write_zarr(
        _levels_ds(pd.date_range("2025-12-01", periods=2), lat, lon, as_geopotential=False),
        tmp_path / "z.zarr",
    )
    out = tmp_path / "o.zarr"
    run_skill(mod.circulation_index, "-i", str(src), "--index", "angola-low", "-o", str(out))
    ds = xr.open_zarr(out)
    mask = ds["angola_low_mask"]
    domain = (lat >= -35) & (lat <= 0)
    n_domain = domain.sum() * ((lon >= 5) & (lon <= 55)).sum()
    assert int(mask.sum()) == pytest.approx(0.05 * n_domain, abs=6)
    assert int(mask.sel(latitude=-14.0, longitude=20.0)) == 1
    assert int(mask.sel(latitude=-30.0, longitude=50.0)) == 0
    expected = float(
        xr.DataArray(_z850(lat, lon), dims=("latitude", "longitude")).where(mask == 1).mean()
    )
    np.testing.assert_allclose(ds["angola_low"].values, expected, rtol=1e-6)


def test_angola_low_mask_uses_djf_only(mod, tmp_path):
    lat, lon = _grid()
    times = pd.DatetimeIndex(["2025-11-01", "2025-12-01"])
    ds_nov = _levels_ds(times[:1], lat, lon, z850=_z850(lat, lon, centre=(-30.0, 45.0)))
    ds_dec = _levels_ds(times[1:], lat, lon)
    src = write_zarr(xr.concat([ds_nov, ds_dec], "time"), tmp_path / "z.zarr")
    out = tmp_path / "o.zarr"
    run_skill(mod.circulation_index, "-i", str(src), "--index", "angola-low", "-o", str(out))
    mask = xr.open_zarr(out)["angola_low_mask"]
    assert int(mask.sel(latitude=-14.0, longitude=20.0)) == 1
    assert int(mask.sel(latitude=-30.0, longitude=45.0)) == 0


def test_named_level_variables(mod, tmp_path):
    lat, lon = _grid()
    ds = xr.Dataset(
        {
            "geopotential_height_500hpa": (
                ("time", "latitude", "longitude"),
                _z500(lat, lon)[None],
                {"units": "m"},
            ),
            "geopotential_height_850hpa": (
                ("time", "latitude", "longitude"),
                _z850(lat, lon)[None],
                {"units": "m"},
            ),
        },
        coords={"time": [np.datetime64("2026-01-05", "ns")], "latitude": lat, "longitude": lon},
    )
    src = write_zarr(ds, tmp_path / "z.zarr")
    out = tmp_path / "o.zarr"
    run_skill(mod.circulation_index, "-i", str(src), "-o", str(out))
    res = xr.open_zarr(out)
    np.testing.assert_allclose(res["botswana_high"].values, 5779.0, atol=1e-2)
    assert "angola_low" in res


def test_forecast_anomaly_uses_valid_time_and_reference_mask(mod, tmp_path):
    # Reference: 1.5 degree grid, three Januaries; the box value on Jan 1 is 5800 + 10 * k
    # and on Jan 2 it is 5900 + 10 * k for year k = 0, 1, 2 (z500 field shifted by a constant).
    lat_r = np.arange(-39.0, 0.1, 1.5)
    lon_r = np.arange(0.0, 60.1, 1.5)
    parts = []
    for k, year in enumerate((2000, 2001, 2002)):
        for day, base in ((1, 0.0), (2, 100.0)):
            d = _levels_ds([f"{year}-01-{day:02d}"], lat_r, lon_r, as_geopotential=False)
            box = float(
                xr.DataArray(_z500(lat_r, lon_r), dims=("latitude", "longitude"))
                .where(mod.box_mask(d, mod.BOTSWANA_BOX))
                .mean()
            )
            shift = 5800.0 + base + 10.0 * k - box
            d["geopotential_height"].loc[{"level": 500}] = (
                d["geopotential_height"].sel(level=500) + shift
            )
            parts.append(d)
    ref = write_zarr(xr.concat(parts, "time"), tmp_path / "ref.zarr")

    # Forecast on a 0.5 degree grid: init 2026-01-01, steps 0 and 1 day, two members.
    lat, lon = _grid(0.5)
    z = np.stack([_z850(lat, lon), _z500(lat, lon)])
    data = np.broadcast_to(z, (2, 2, 2, lat.size, lon.size)).copy()  # step, number, level, ...
    fc = xr.Dataset(
        {
            "gh": (
                ("step", "number", "level", "latitude", "longitude"),
                data.astype("float32"),
                {"units": "gpm"},
            )
        },
        coords={
            "time": np.datetime64("2026-01-01", "ns"),
            "step": pd.to_timedelta([0, 1], unit="D").values,
            "number": [0, 1],
            "level": ("level", [850.0, 500.0], {"units": "hPa"}),
            "latitude": lat,
            "longitude": lon,
        },
    ).expand_dims("time")
    src = write_zarr(fc, tmp_path / "fc.zarr")
    out = tmp_path / "o.zarr"
    run_skill(
        mod.circulation_index, "-i", str(src), "--reference", str(ref), "--window-days", "1",
        "-o", str(out),
    )  # fmt: skip
    ds = xr.open_zarr(out)
    assert set(ds["botswana_high"].dims) == {"time", "step", "number"}
    value = float(ds["botswana_high"].isel(time=0, step=0, number=0))
    a0 = ds["botswana_high_anomaly"].isel(time=0, number=0).values
    np.testing.assert_allclose(a0, [value - 5810.0, value - 5910.0], atol=1e-2)
    np.testing.assert_allclose(
        ds["botswana_high_std"].isel(time=0, number=0).values, a0 / 10.0, rtol=1e-4
    )
    assert ds.attrs["reference_years"] == "2000-2002"
    # The Angola Low mask comes from the 1.5 degree reference, mapped to the 0.5 degree grid.
    mask = ds["angola_low_mask"]
    assert mask.sizes["latitude"] == lat.size
    assert int(mask.sel(latitude=-14.0, longitude=20.0)) == 1


@pytest.mark.parametrize(
    "case",
    ["no-500", "bad-units", "years-without-ref", "box-outside"],
)
def test_usage_errors_exit_2(mod, tmp_path, case):
    lat, lon = _grid()
    ds = _levels_ds(pd.date_range("2026-01-01", periods=2), lat, lon)
    argv = []
    if case == "no-500":
        ds = ds.sel(level=[850])
        argv = ["--index", "botswana-high"]
    elif case == "bad-units":
        ds["geopotential"].attrs["units"] = "K"
    elif case == "years-without-ref":
        argv = ["--reference-years", "1991-2020"]
    elif case == "box-outside":
        ds = ds.sel(latitude=slice(-10, 0))
        argv = ["--index", "botswana-high"]
    src = write_zarr(ds, tmp_path / "z.zarr")
    with pytest.raises(SystemExit) as exc:
        run_skill(mod.circulation_index, "-i", str(src), *argv, "-o", str(tmp_path / "o.zarr"))
    assert exc.value.code == 2
