"""Tests for align-time on synthetic daily, weekly, monthly and forecast Zarrs."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, make_forecast, make_gridded, make_point_obs, run_skill, write_zarr


@pytest.fixture
def mod():
    return load_skill("align-time", "align_time")


def _daily(dates, fill=1.0, interval="1 day", hour=0):
    """Gridded daily rates on the given dates (YYYY-MM-DD), values fill + day index."""
    ds = make_gridded(n_time=len(dates), lats=(1.0, 2.0), lons=(10.0,))
    times = pd.to_datetime(dates) + pd.Timedelta(hours=hour)
    ds = ds.assign_coords(time=("time", times.values.astype("datetime64[ns]"), ds.time.attrs))
    ds["precip"].values[:] = fill + np.arange(len(dates))[:, None, None]
    if interval:
        ds["precip"].attrs["data_interval"] = interval
    return ds


def _write(tmp_path, name, ds):
    return str(write_zarr(ds, tmp_path / f"{name}.zarr"))


def _run(mod, tmp_path, inputs, *extra):
    argv, outs = [], []
    for k, ds in enumerate(inputs):
        argv += ["-i", _write(tmp_path, f"in{k}", ds)]
        outs.append(tmp_path / f"out{k}.zarr")
    for out in outs:
        argv += ["-o", str(out)]
    run_skill(mod.align_time, *argv, *extra)
    return [xr.open_zarr(out, consolidated=True).load() for out in outs]


def _fails(mod, tmp_path, capsys, inputs, *extra):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, inputs, *extra)
    assert exc.value.code == 2
    return capsys.readouterr().err


def _dates(ds):
    return [str(t)[:10] for t in ds["time"].values]


def test_outer_join_pads_each_input_with_nan(mod, tmp_path):
    a = _daily(["2026-03-01", "2026-03-02", "2026-03-04"], fill=10.0)
    b = _daily(["2026-03-02", "2026-03-03"], fill=20.0)
    out_a, out_b = _run(mod, tmp_path, [a, b], "--join", "outer")
    want = ["2026-03-01", "2026-03-02", "2026-03-03", "2026-03-04"]
    assert _dates(out_a) == _dates(out_b) == want
    pa = out_a["precip"].isel(latitude=0, longitude=0).values
    pb = out_b["precip"].isel(latitude=0, longitude=0).values
    np.testing.assert_array_equal(pa, [10.0, 11.0, np.nan, 12.0])
    np.testing.assert_array_equal(pb, [np.nan, 20.0, 21.0, np.nan])
    # Units, sample length and the time coord's attrs pass through.
    assert out_a["precip"].attrs["units"] == "mm day-1"
    assert out_a["precip"].attrs["data_interval"] == "1 day"
    assert out_a["time"].attrs["standard_name"] == "time"


def test_inner_join_keeps_shared_labels(mod, tmp_path, capsys):
    a = _daily(["2026-03-01", "2026-03-02", "2026-03-04"])
    b = _daily(["2026-03-02", "2026-03-03", "2026-03-04"])
    out_a, out_b = _run(mod, tmp_path, [a, b], "--join", "inner")
    assert _dates(out_a) == _dates(out_b) == ["2026-03-02", "2026-03-04"]
    assert "1 dropped, 0 added" in capsys.readouterr().err


def test_reference_axis_drops_and_pads(mod, tmp_path):
    ref = _write(tmp_path, "ref", _daily(["2026-03-02", "2026-03-03", "2026-03-05"]))
    a = _daily(["2026-03-01", "2026-03-02", "2026-03-03"], fill=5.0)
    (out,) = _run(mod, tmp_path, [a], "--reference", ref)
    assert _dates(out) == ["2026-03-02", "2026-03-03", "2026-03-05"]
    vals = out["precip"].isel(latitude=0, longitude=0).values
    np.testing.assert_array_equal(vals, [6.0, 7.0, np.nan])


def test_times_list_comma_and_repeated(mod, tmp_path):
    a = _daily(["2026-03-01", "2026-03-02", "2026-03-03"])
    (out,) = _run(mod, tmp_path, [a], "--times", "2026-03-03,2026-02-28", "--times", "2026-03-01")
    assert _dates(out) == ["2026-02-28", "2026-03-01", "2026-03-03"]
    assert np.isnan(out["precip"].isel(time=0)).all()


def test_generated_axis_fills_gaps_and_keeps_06utc_clock(mod, tmp_path):
    a = _daily(["2026-03-02", "2026-03-04"], hour=6)
    (out,) = _run(
        mod,
        tmp_path,
        [a],
        "--start-time",
        "2026-03-01",
        "--end-time",
        "2026-03-05",
        "--spacing",
        "1 day",
    )
    times = pd.DatetimeIndex(out["time"].values)
    assert list(times.strftime("%m-%d %H")) == [
        "03-01 06",
        "03-02 06",
        "03-03 06",
        "03-04 06",
        "03-05 06",
    ]
    vals = out["precip"].isel(latitude=0, longitude=0).values
    np.testing.assert_array_equal(vals, [np.nan, 1.0, np.nan, 2.0, np.nan])


def test_generated_monthly_axis_extends_bounds(mod, tmp_path):
    a = _daily(["2026-01-01", "2026-02-01", "2026-04-01"], interval=None)
    starts = a["time"].values
    ends = (pd.DatetimeIndex(starts) + pd.offsets.MonthBegin(1)).values
    a = a.assign_coords(time_bounds=(("time", "nv"), np.stack([starts, ends], axis=1)))
    a["time"].attrs["bounds"] = "time_bounds"
    (out,) = _run(
        mod,
        tmp_path,
        [a],
        "--start-time",
        "2026-01-01",
        "--end-time",
        "2026-05-31",
        "--spacing",
        "1 month",
    )
    assert _dates(out) == ["2026-01-01", "2026-02-01", "2026-03-01", "2026-04-01", "2026-05-01"]
    bounds = pd.DatetimeIndex(out["time_bounds"].values[:, 1])
    assert list(bounds.strftime("%Y-%m-%d")) == [
        "2026-02-01",
        "2026-03-01",
        "2026-04-01",
        "2026-05-01",
        "2026-06-01",
    ]


def test_generated_spacing_must_match_input_spacing(mod, tmp_path, capsys):
    weekly = _daily(["2026-03-02", "2026-03-09"], interval=None)
    weekly["precip"].attrs["aggregation_period"] = "7 day"
    err = _fails(
        mod,
        tmp_path,
        capsys,
        [weekly],
        "--start-time",
        "2026-03-02",
        "--end-time",
        "2026-03-15",
        "--spacing",
        "1 day",
    )
    assert "spacing of 7 day" in err and "regularize-time" in err


def test_generated_axis_off_the_input_labels(mod, tmp_path, capsys):
    # Weekly means on Mondays; a range starting on a Sunday never meets them.
    weekly = _daily(["2026-03-02", "2026-03-09"], interval="7 day")
    err = _fails(
        mod,
        tmp_path,
        capsys,
        [weekly],
        "--start-time",
        "2026-03-01",
        "--end-time",
        "2026-03-20",
        "--spacing",
        "7 day",
    )
    assert "start --start-time on one of its labels" in err


def test_daily_values_a_week_apart_keep_daily_spacing(mod, tmp_path, capsys):
    # One day per week is still daily data: a 7-day range would pass it off as weekly.
    mondays = _daily(["2026-03-02", "2026-03-09"])
    err = _fails(
        mod,
        tmp_path,
        capsys,
        [mondays],
        "--start-time",
        "2026-03-02",
        "--end-time",
        "2026-03-15",
        "--spacing",
        "7 day",
    )
    assert "spacing of 1 day" in err and "--times" in err


def _weekly_per_daily_init():
    """Weekly forecast values, one per daily init, on valid dates: 7-day windows a day apart."""
    days = [str(d.date()) for d in pd.date_range("2026-03-01", "2026-03-21")]
    ds = _daily(days, interval="7 day")
    ds["precip"].attrs["aggregation_period"] = "7 day"
    return ds


@pytest.mark.parametrize("spacing", ["1 day", "7 day"])
def test_overlapping_windows_fit_no_spacing(mod, tmp_path, capsys, spacing):
    err = _fails(
        mod,
        tmp_path,
        capsys,
        [_weekly_per_daily_init()],
        "--start-time",
        "2026-03-02",
        "--end-time",
        "2026-03-16",
        "--spacing",
        spacing,
    )
    assert "7 day long" in err and "1 day apart" in err and "windows overlap" in err
    assert "--times" in err and "--reference" in err


def test_overlapping_windows_cut_to_dates_with_times(mod, tmp_path):
    (out,) = _run(
        mod, tmp_path, [_weekly_per_daily_init()], "--times", "2026-03-02,2026-03-09,2026-03-23"
    )
    assert _dates(out) == ["2026-03-02", "2026-03-09", "2026-03-23"]
    # 2026-03-01 holds 1.0, so 03-02 and 03-09 hold 2.0 and 9.0; 03-23 has no forecast.
    np.testing.assert_array_equal(
        out["precip"].isel(latitude=0, longitude=0).values, [2.0, 9.0, np.nan]
    )
    assert out["precip"].attrs["data_interval"] == "7 day"


def test_different_sample_lengths_refused(mod, tmp_path, capsys):
    daily = _daily(["2026-03-02", "2026-03-09"])
    weekly = _daily(["2026-03-02", "2026-03-09"], interval="1 day")
    weekly["precip"].attrs["aggregation_period"] = "7 day"
    err = _fails(mod, tmp_path, capsys, [daily, weekly], "--join", "outer")
    assert "1 day" in err and "7 day" in err and "aggregate-temporal" in err


def test_aggregated_to_one_day_matches_native_daily(mod, tmp_path):
    native = _daily(["2026-03-01", "2026-03-02"])
    rolled = _daily(["2026-03-02", "2026-03-03"])
    rolled["precip"].attrs["aggregation_period"] = "1 day"
    out_a, out_b = _run(mod, tmp_path, [native, rolled], "--join", "outer")
    assert _dates(out_a) == _dates(out_b) == ["2026-03-01", "2026-03-02", "2026-03-03"]


def test_coverage_of_added_labels_is_zero(mod, tmp_path):
    a = _daily(["2026-03-01", "2026-03-03"])
    a = a.assign_coords(aggregation_coverage=("time", [1.0, 0.5], {"units": "1"}))
    (out,) = _run(mod, tmp_path, [a], "--times", "2026-03-01,2026-03-02,2026-03-03")
    np.testing.assert_array_equal(out["aggregation_coverage"].values, [1.0, 0.0, 0.5])


def test_integer_variable_becomes_float(mod, tmp_path, capsys):
    a = _daily(["2026-03-01", "2026-03-03"])
    a["count"] = ("time", np.array([3, 4], dtype="int32"))
    (out,) = _run(mod, tmp_path, [a], "--times", "2026-03-01,2026-03-02,2026-03-03")
    np.testing.assert_array_equal(out["count"].values, [3.0, np.nan, 4.0])


def test_bool_coord_on_time_needs_dropping_before_padding(mod, tmp_path, capsys):
    a = _daily(["2026-03-01", "2026-03-03"])
    a = a.assign_coords(is_forecast=("time", [False, True]))
    err = _fails(mod, tmp_path, capsys, [a], "--times", "2026-03-01,2026-03-02")
    assert "drop --name is_forecast" in err


def test_bool_coord_kept_when_only_dropping(mod, tmp_path):
    a = _daily(["2026-03-01", "2026-03-03"])
    a = a.assign_coords(is_forecast=("time", [False, True]))
    (out,) = _run(mod, tmp_path, [a], "--times", "2026-03-03")
    assert out["is_forecast"].dtype == bool and bool(out["is_forecast"].values[0])


def test_station_obs_on_a_gridded_reference(mod, tmp_path):
    ref = _write(tmp_path, "ref", _daily(["2026-01-02", "2026-01-03", "2026-01-04"]))
    st = make_point_obs(n_time=3, n_points=2, start="2026-01-01", fill=2.0)
    st["precip"].attrs["data_interval"] = "1 day"
    (out,) = _run(mod, tmp_path, [st], "--reference", ref)
    assert _dates(out) == ["2026-01-02", "2026-01-03", "2026-01-04"]
    assert out["precip"].dims == ("point_id", "time")
    assert np.isnan(out["precip"].isel(time=2)).all()


def test_forecast_leads_need_step_to_time_or_step_axis(mod, tmp_path, capsys):
    obs = _daily(["2026-01-02", "2026-01-03"])
    fc = make_forecast(n_step=2, init="2026-01-01")
    err = _fails(mod, tmp_path, capsys, [obs, fc], "--join", "outer")
    assert "step-to-time" in err


def test_align_leads_of_two_forecasts(mod, tmp_path):
    short = make_forecast(n_step=2, init="2026-01-01", fill=3.0, members=2)
    long = make_forecast(n_step=4, init="2026-01-01", fill=4.0)
    out_s, out_l = _run(mod, tmp_path, [short, long], "--join", "outer")
    days = [int(s / np.timedelta64(1, "D")) for s in out_s["step"].values]
    assert days == [1, 2, 3, 4]
    assert out_s["precip"].dims == ("number", "step", "latitude", "longitude")
    assert np.isnan(out_s["precip"].isel(step=3)).all()
    assert (out_l["precip"] == 4.0).all()
    # Leads on step take durations in --times.
    (cut,) = _run(mod, tmp_path, [long], "--times", "2D,3D")
    assert [int(s / np.timedelta64(1, "D")) for s in cut["step"].values] == [2, 3]


def test_init_axis_and_valid_axis_refused(mod, tmp_path, capsys):
    obs = _daily(["2026-01-01", "2026-01-02"])
    inits = _daily(["2026-01-01", "2026-01-02"])
    inits["time"].attrs["standard_name"] = "forecast_reference_time"
    err = _fails(mod, tmp_path, capsys, [obs, inits], "--join", "inner")
    assert "forecast inits" in err


def test_bounds_must_describe_the_same_window(mod, tmp_path, capsys):
    a = _daily(["2026-03-01", "2026-03-02"], interval=None)
    starts = a["time"].values
    a = a.assign_coords(
        time_bounds=(("time", "nv"), np.stack([starts - np.timedelta64(1, "D"), starts], axis=1))
    )
    b = _daily(["2026-03-01", "2026-03-02"])
    err = _fails(mod, tmp_path, capsys, [a, b], "--join", "outer")
    assert "different windows" in err


def test_no_shared_label_refused(mod, tmp_path, capsys):
    a = _daily(["2026-03-01", "2026-03-02"])
    err = _fails(mod, tmp_path, capsys, [a], "--times", "2026-04-01")
    assert "shares no time label" in err


def test_needs_one_output_per_input(mod, tmp_path, capsys):
    a = _write(tmp_path, "a", _daily(["2026-03-01"]))
    b = _write(tmp_path, "b", _daily(["2026-03-01"]))
    with pytest.raises(SystemExit) as exc:
        run_skill(
            mod.align_time, "-i", a, "-i", b, "-o", str(tmp_path / "o.zarr"), "--join", "outer"
        )
    assert exc.value.code == 2
    assert "one -o per -i" in capsys.readouterr().err


@pytest.mark.parametrize(
    "extra",
    [
        (),
        ("--join", "outer", "--times", "2026-03-01"),
        ("--start-time", "2026-03-01", "--end-time", "2026-03-02"),
        ("--times", "2026-03-01T06:00Z"),
        ("--join", "inner"),
    ],
)
def test_bad_axis_arguments(mod, tmp_path, capsys, extra):
    _fails(mod, tmp_path, capsys, [_daily(["2026-03-01", "2026-03-02"])], *extra)


def test_each_output_keeps_its_own_attrs(mod, tmp_path):
    # Input 1's source and sample-length stamps must not spread to input 2's output.
    a = _daily(["2026-03-01", "2026-03-02"], interval=None)
    a.attrs["weather_skills_source"] = "chirps"
    a["precip"].attrs.update(aggregation_period="1 day", long_name="CHIRPS rainfall")
    b = _daily(["2026-03-02", "2026-03-03"], interval=None)
    out_a, out_b = _run(mod, tmp_path, [a, b], "--join", "outer")
    assert out_a.attrs["weather_skills_source"] == "chirps"
    assert out_a["precip"].attrs["aggregation_period"] == "1 day"
    assert "weather_skills_source" not in out_b.attrs
    assert "aggregation_period" not in out_b["precip"].attrs
    assert "long_name" not in out_b["precip"].attrs
    assert "weather_skills_input_path" not in out_b.attrs
    for out in (out_a, out_b):
        assert '"align-time"' in out.attrs["weather_skills_history"]
