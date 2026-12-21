"""Tests for percent-of-normal."""

from __future__ import annotations

import json

import numpy as np
import pytest
import xarray as xr
from conftest import load_skill, make_forecast, make_gridded, run_skill, write_zarr


@pytest.fixture
def mod():
    return load_skill("percent-of-normal", "percent_of_normal")


def _pair(tmp_path, a=3.0, b=4.0, units_b="mm", attrs_b=None):
    da = make_forecast(n_step=2, fill=a)
    db = make_forecast(n_step=2, fill=b)
    db["precip"].attrs["units"] = units_b
    db["precip"].attrs.update(attrs_b or {})
    return str(write_zarr(da, tmp_path / "a.zarr")), str(write_zarr(db, tmp_path / "b.zarr"))


def _run(mod, out, *args):
    run_skill(mod.percent_of_normal, "-o", str(out), *args)
    return xr.open_zarr(out)


def _refused(mod, tmp_path, *args):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path / "o.zarr", *args)
    assert exc.value.code == 2


def test_percent_and_attrs(mod, tmp_path):
    a, b = _pair(tmp_path)
    res = _run(mod, tmp_path / "o.zarr", "-i", a, "-i", b)
    np.testing.assert_allclose(res["precip"].values, 75.0)
    attrs = res["precip"].attrs
    assert attrs["units"] == "%"
    assert attrs["long_name"] == "Total precipitation percent of normal"
    assert "standard_name" not in attrs
    history = json.loads(res.attrs["weather_skills_history"])
    assert history[-1]["skill"] == "percent-of-normal"


def test_normal_converted_to_field_units(mod, tmp_path):
    a, b = _pair(tmp_path, a=3.0, b=0.004, units_b="m")
    res = _run(mod, tmp_path / "o.zarr", "-i", a, "-i", b)
    np.testing.assert_allclose(res["precip"].values, 75.0)


def test_climatology_broadcasts_over_time(mod, tmp_path):
    field = write_zarr(make_gridded(n_time=3, fill=6.0), tmp_path / "f.zarr")
    clim = make_gridded(n_time=1, fill=4.0).isel(time=0, drop=True)
    normal = write_zarr(clim, tmp_path / "n.zarr")
    res = _run(mod, tmp_path / "o.zarr", "-i", str(field), "-i", str(normal))
    assert res["precip"].sizes["time"] == 3
    np.testing.assert_allclose(res["precip"].values, 150.0)


def test_zero_normal_is_nan(mod, tmp_path):
    a, b = _pair(tmp_path, b=0.0)
    res = _run(mod, tmp_path / "o.zarr", "-i", a, "-i", b)
    assert np.isnan(res["precip"].values).all()


@pytest.mark.parametrize("floor,masked", [("1 mm", False), ("5 mm", True), ("0.005 m", True)])
def test_min_normal_masks_dry_cells(mod, tmp_path, floor, masked):
    a, b = _pair(tmp_path)  # normal = 4 mm
    res = _run(mod, tmp_path / "o.zarr", "-i", a, "-i", b, "--min-normal", floor)
    assert np.isnan(res["precip"].values).all() == masked


def test_min_normal_bad_units(mod, tmp_path):
    a, b = _pair(tmp_path)
    _refused(mod, tmp_path, "-i", a, "-i", b, "--min-normal", "3 K")


def test_needs_exactly_two_inputs(mod, tmp_path):
    a, b = _pair(tmp_path)
    _refused(mod, tmp_path, "-i", a)
    _refused(mod, tmp_path, "-i", a, "-i", b, "-i", b)


def test_rate_against_total_refused(mod, tmp_path):
    a, b = _pair(tmp_path, units_b="mm day-1")
    _refused(mod, tmp_path, "-i", a, "-i", b)


def test_totals_over_different_periods_refused(mod, tmp_path):
    da = make_forecast(n_step=2, fill=3.0)
    da["precip"].attrs["aggregation_period"] = "7 day"
    a = str(write_zarr(da, tmp_path / "a7.zarr"))
    _, b = _pair(tmp_path, attrs_b={"aggregation_period": "1 day"})
    _refused(mod, tmp_path, "-i", a, "-i", b)


@pytest.mark.parametrize("period_b", ["7 day", "1 week"])
def test_totals_same_period(mod, tmp_path, period_b):
    da = make_forecast(n_step=2, fill=3.0)
    da["precip"].attrs["aggregation_period"] = "7 day"
    a = str(write_zarr(da, tmp_path / "a7.zarr"))
    _, b = _pair(tmp_path, attrs_b={"aggregation_period": period_b})
    res = _run(mod, tmp_path / "o.zarr", "-i", a, "-i", b)
    np.testing.assert_allclose(res["precip"].values, 75.0)


def test_temperature_refused(mod, tmp_path):
    paths = []
    for name, fill in (("ta", 25.0), ("tb", 20.0)):
        ds = make_gridded(n_time=2, name="t2m", fill=fill)
        ds["t2m"].attrs = {"units": "degree_Celsius"}
        paths.append(str(write_zarr(ds, tmp_path / f"{name}.zarr")))
    _refused(mod, tmp_path, "-i", paths[0], "-i", paths[1])


def test_broadcast_guard(mod, tmp_path):
    a = write_zarr(make_gridded(n_time=2), tmp_path / "a.zarr")
    clim = make_gridded(n_time=2).rename(time="dayofyear").assign_coords(dayofyear=[1, 2])
    b = write_zarr(clim, tmp_path / "b.zarr")
    _refused(mod, tmp_path, "-i", str(a), "-i", str(b))


def test_no_shared_variable(mod, tmp_path):
    a = write_zarr(make_gridded(n_time=2), tmp_path / "a.zarr")
    b = write_zarr(make_gridded(n_time=2, name="rain"), tmp_path / "b.zarr")
    _refused(mod, tmp_path, "-i", str(a), "-i", str(b))
