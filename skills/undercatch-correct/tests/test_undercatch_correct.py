"""Tests for undercatch-correct with synthetic monthly factor GeoTIFFs."""

from __future__ import annotations

import numpy as np
import pytest
import rasterio
import xarray as xr
from conftest import load_skill, make_forecast, make_gridded, make_point_obs, run_skill, write_zarr
from rasterio.transform import from_origin


@pytest.fixture
def mod():
    return load_skill("undercatch-correct", "undercatch")


@pytest.fixture
def factors(tmp_path):
    """Month m has factor 1 + m/100 everywhere, except 1.5 in the cell 1.0–1.5N, 10.0–10.5E."""
    folder = tmp_path / "lw"
    folder.mkdir()
    for m in range(1, 13):
        grid = np.full((360, 720), 1 + m / 100, dtype=np.float32)
        grid[177, 380] = 1.5  # row (90-1.0)/0.5 - 1 → 1.0–1.5N; col (10+180)/0.5 → 10.0–10.5E
        with rasterio.open(
            folder / f"legates_corrfactor_0.5Deg.90N90S.{m:02d}.tif",
            "w",
            driver="GTiff",
            height=360,
            width=720,
            count=1,
            dtype="float32",
            crs="EPSG:4326",
            transform=from_origin(-180, 90, 0.5, 0.5),
        ) as dst:
            dst.write(grid, 1)
    return folder


def _run(mod, tmp_path, ds, factors, *extra):
    inp = write_zarr(ds, tmp_path / "in.zarr")
    out = tmp_path / "out.zarr"
    run_skill(
        mod.undercatch,
        "-i",
        str(inp),
        "-v",
        "precip",
        "--factors-dir",
        str(factors),
        *extra,
        "-o",
        str(out),
    )
    return xr.open_zarr(out, consolidated=True).load()


def test_gridded_month_and_cell(mod, tmp_path, factors):
    # Jan 31 and Feb 1: factor changes with the month; one cell has 1.5.
    ds = make_gridded(n_time=2, start="2026-01-31", lats=(1.2, 2.2), lons=(10.2, 11.2), fill=10.0)
    res = _run(mod, tmp_path, ds, factors)
    p = res["precip"]
    assert p.sel(latitude=1.2, longitude=10.2).values.tolist() == pytest.approx([15.0, 15.0])
    assert p.sel(latitude=2.2, longitude=11.2).values.tolist() == pytest.approx([10.1, 10.2])
    assert p.attrs["units"] == "mm day-1"
    assert "applied" in p.attrs["undercatch_correction"]


def test_stations(mod, tmp_path, factors):
    ds = make_point_obs(n_time=1, n_points=2, start="2026-07-01", fill=2.0)  # S0 at 1N, 10E
    ds = ds.assign_coords(latitude=("point_id", [1.2, -3.0]), longitude=("point_id", [10.2, 40.0]))
    res = _run(mod, tmp_path, ds, factors)
    assert res["precip"].isel(time=0).values.tolist() == pytest.approx([3.0, 2.14])


def test_forecast_remove_uses_valid_month(mod, tmp_path, factors):
    # Init Jan 30, steps 1–3 days: valid Jan 31, Feb 1, Feb 2.
    ds = make_forecast(n_step=3, init="2026-01-30", lats=(5.0,), lons=(20.0,), fill=10.2, members=2)
    res = _run(mod, tmp_path, ds, factors, "--remove")
    p = res["precip"].isel(number=0, latitude=0, longitude=0).values
    assert p.tolist() == pytest.approx([10.2 / 1.01, 10.0, 10.0])
    assert "divided out" in res["precip"].attrs["undercatch_correction"]


def test_refuses_second_correction(mod, tmp_path, factors):
    ds = make_gridded(fill=1.0)
    ds["precip"].attrs["undercatch_correction"] = "Legates-Willmott factor applied"
    with pytest.raises(SystemExit):
        _run(mod, tmp_path, ds, factors)
