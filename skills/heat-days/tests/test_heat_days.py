"""Tests for heat-days on hand-checkable synthetic series."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, run_skill, write_zarr


@pytest.fixture
def mod():
    return load_skill("heat-days", "heat")


LAT = np.array([-20.0, -19.0])
LON = np.array([25.0, 26.0])


def _grid(values, start, tmin=None, units="degC"):
    """Same daily series in every cell of a 2 x 2 grid."""
    values = np.asarray(values, dtype="float32")
    times = pd.date_range(start, periods=values.size, freq="D")
    cube = np.broadcast_to(values[:, None, None], (values.size, 2, 2)).copy()
    data = {"tmax": (("time", "latitude", "longitude"), cube, {"units": units})}
    if tmin is not None:
        tn = np.broadcast_to(np.asarray(tmin, "float32")[:, None, None], cube.shape).copy()
        data["tmin"] = (("time", "latitude", "longitude"), tn, {"units": units})
    return xr.Dataset(data, coords={"time": times, "latitude": LAT, "longitude": LON})


def _run(mod, tmp_path, ds, *argv, ref=None):
    src = write_zarr(ds, tmp_path / "in.zarr")
    args = ["-i", str(src)]
    if ref is not None:
        args += ["--reference", str(write_zarr(ref, tmp_path / "ref.zarr"))]
    out = tmp_path / "out.zarr"
    run_skill(mod.heat_days, *args, *argv, "-o", str(out))
    return xr.open_zarr(out).isel(latitude=0, longitude=0).load()


def test_fixed_thresholds_and_window(mod, tmp_path):
    tx = [28, 31, 36, 30, 35.5, 29, 40]
    res = _run(mod, tmp_path, _grid(tx, "2026-11-01"), "--start-time", "2026-11-02")
    assert float(res["days_above_30"]) == 4  # 31, 36, 35.5, 40 (30 itself is not above)
    assert float(res["days_above_35"]) == 3
    assert float(res["valid_days"]) == 6
    assert "hot_days" not in res
    assert res.attrs["count_period"] == "2026-11-02 to 2026-11-07"


def test_kelvin_input_and_custom_threshold(mod, tmp_path):
    tx = np.array([30.0, 33.0, 38.0]) + 273.15
    res = _run(mod, tmp_path, _grid(tx, "2026-11-01", units="K"), "--threshold", "32")
    assert float(res["days_above_32"]) == 2


def test_hot_spells_against_calendar_percentile(mod, tmp_path):
    ref = _grid(np.full(365 * 3, 30.0), "2001-01-01")  # 90th percentile is 30 on every day
    tx = [31, 31, 31, 25, 31, 31, 25, 31, 31, 31, 31]
    res = _run(mod, tmp_path, _grid(tx, "2026-11-01"), ref=ref)
    assert float(res["hot_days"]) == 9
    assert float(res["hot_spell_days"]) == 7
    assert float(res["hot_spells"]) == 2
    assert float(res["longest_hot_spell"]) == 4
    assert float(res["tmax_threshold_mean"]) == pytest.approx(30.0)
    assert res.attrs["reference_years"] == "2001-2003"


def test_spell_before_window_counts_its_days_inside(mod, tmp_path):
    ref = _grid(np.full(365 * 2, 30.0), "2001-01-01")
    tx = [31, 31, 31, 31, 25, 25]
    res = _run(mod, tmp_path, _grid(tx, "2026-11-01"), "--start-time", "2026-11-03", ref=ref)
    assert float(res["hot_spell_days"]) == 2
    assert float(res["hot_spells"]) == 1
    assert float(res["longest_hot_spell"]) == 4


def test_ehf_heatwave_days_and_value(mod, tmp_path):
    # Reference daily mean temperature cycles through 10..29 with spikes: T95 is its 95th
    # percentile.
    ref_dmt = np.tile(np.arange(10.0, 30.0), 40)
    for k in range(25, ref_dmt.size - 3, 60):  # a three-day heat spike every 60 days
        ref_dmt[k : k + 3] = 34.0 + (k % 7)
    ref = _grid(ref_dmt + 5, "2001-01-01", tmin=ref_dmt - 5)
    t95 = float(np.percentile(ref_dmt, 95))
    dmt = np.array([20.0] * 30 + [40.0] * 3)
    ds = _grid(dmt + 5, "2026-10-01", tmin=dmt - 5)
    res = _run(mod, tmp_path, ds, "--start-time", "2026-10-31", ref=ref)
    # Periods starting on days 29 (20, 40, 40) and 30 (40, 40, 40) are positive; the one starting
    # on day 31 runs past the data. Days 29-32 are heatwave days; 29 is before the window.
    assert float(res["ehf_heatwave_days"]) == 3
    assert float(res["ehf_t95"]) == pytest.approx(t95, abs=1e-4)
    assert float(res["ehf_max"]) == pytest.approx((40.0 - t95) * 20.0, rel=1e-4)
    ref_ehf = mod.excess_heat_factor(ref_dmt.astype("float32")[:, None], np.float32(t95))[:, 0]
    pos = ref_ehf[ref_ehf > 0]
    assert float(res["ehf85"]) == pytest.approx(float(np.percentile(pos, 85)), rel=1e-4)
    assert float(res["ehf_extreme_days"]) <= float(res["ehf_severe_days"]) <= 3


def test_daily_flags(mod, tmp_path):
    ref = _grid(np.full(365 * 2, 30.0), "2001-01-01")
    tx = [31, 31, 31, 25]
    src = write_zarr(_grid(tx, "2026-11-01"), tmp_path / "in.zarr")
    out = tmp_path / "out.zarr"
    run_skill(
        mod.heat_days, "-i", str(src), "--reference", str(write_zarr(ref, tmp_path / "r.zarr")),
        "--daily", "-o", str(out),
    )  # fmt: skip
    ds = xr.open_zarr(out).isel(latitude=0, longitude=0)
    assert ds.sizes["time"] == 4
    assert list(ds["hot_spell_days"].values) == [1, 1, 1, 0]
    assert list(ds["days_above_30"].values) == [1, 1, 1, 0]


def test_forecast_steps_and_members(mod, tmp_path):
    ref = _grid(np.full(365 * 2, 30.0), "2001-01-01")
    vals = np.array([[31, 31, 31, 25, 25], [25, 31, 25, 31, 36]], dtype="float32")  # member, step
    cube = np.broadcast_to(vals[:, :, None, None], (2, 5, 2, 2)).copy()
    fc = xr.Dataset(
        {"tmax": (("number", "step", "latitude", "longitude"), cube, {"units": "degC"})},
        coords={
            "time": np.datetime64("2026-12-01", "ns"),
            "step": pd.to_timedelta(np.arange(5), unit="D").values,
            "number": [0, 1],
            "latitude": LAT,
            "longitude": LON,
        },
    )
    res = _run(mod, tmp_path, fc, ref=ref)
    assert list(res["hot_spell_days"].values) == [3, 0]
    assert list(res["days_above_35"].values) == [0, 1]


@pytest.mark.parametrize(
    "case", ["no-tmax", "bad-units", "grid-mismatch", "two-inits", "years-no-ref"]
)
def test_usage_errors_exit_2(mod, tmp_path, case):
    ds = _grid([31, 32, 33], "2026-11-01")
    ref = None
    argv = []
    if case == "no-tmax":
        ds = ds.rename(tmax="foo")
    elif case == "bad-units":
        ds["tmax"].attrs["units"] = "mm"
    elif case == "grid-mismatch":
        ref = _grid(np.full(400, 30.0), "2001-01-01").assign_coords(latitude=LAT + 0.5)
    elif case == "two-inits":
        ds = ds.rename(time="step").assign_coords(
            step=pd.to_timedelta(np.arange(3), unit="D").values
        )
        ds = ds.expand_dims(time=pd.DatetimeIndex(["2026-11-01", "2026-11-02"]))
    elif case == "years-no-ref":
        argv = ["--reference-years", "1991-2020"]
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, ds, *argv, ref=ref)
    assert exc.value.code == 2
