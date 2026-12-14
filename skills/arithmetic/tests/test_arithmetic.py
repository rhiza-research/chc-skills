"""Tests for arithmetic."""

from __future__ import annotations

import numpy as np
import pytest
import xarray as xr
from conftest import load_skill, make_forecast, make_gridded, run_skill, write_zarr


@pytest.fixture
def mod():
    return load_skill("arithmetic", "arithmetic")


def _pair(tmp_path, a=6.0, b=2.0, units_b="mm"):
    da = make_forecast(n_step=2, fill=a)
    db = make_forecast(n_step=2, fill=b)
    db["tp"].attrs["units"] = units_b
    return write_zarr(da, tmp_path / "a.zarr"), write_zarr(db, tmp_path / "b.zarr")


Q = ("--quantity", "test quantity")


def _run(mod, out, *args):
    if "--quantity" not in args:
        args = (*args, *Q)
    run_skill(mod.arithmetic, "-o", str(out), *args)
    return xr.open_zarr(out)


@pytest.mark.parametrize(
    "op,value,units",
    [("add", 8.0, "mm"), ("multiply", 12.0, "mm2"), ("divide", 3.0, "1")],
)
def test_two_inputs(mod, tmp_path, op, value, units):
    a, b = _pair(tmp_path)
    res = _run(mod, tmp_path / "o.zarr", "-i", str(a), "-i", str(b), "--op", op)
    np.testing.assert_allclose(res["tp"].values, value)
    assert res["tp"].attrs["units"] == units


def _totals(tmp_path, period_a, period_b):
    paths = []
    for name, period, fill in (("a", period_a, 6.0), ("b", period_b, 2.0)):
        ds = make_forecast(n_step=2, fill=fill)
        ds["tp"].attrs.update(units="mm", aggregation_period=period)
        paths.append(str(write_zarr(ds, tmp_path / f"{name}.zarr")))
    return paths


@pytest.mark.parametrize("period_b", ["7 day", "1 week"])
def test_add_forecast_totals_same_period(mod, tmp_path, period_b):
    a, b = _totals(tmp_path, "7 day", period_b)
    res = _run(mod, tmp_path / "o.zarr", "-i", a, "-i", b, "--op", "add")
    np.testing.assert_allclose(res["tp"].values, 8.0)


def test_add_forecast_totals_different_periods_refused(mod, tmp_path):
    a, b = _totals(tmp_path, "7 day", "1 day")
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path / "o.zarr", "-i", a, "-i", b, "--op", "add")
    assert exc.value.code == 2


def test_ratio_attrs_and_percent(mod, tmp_path):
    a, b = _pair(tmp_path, a=3.0, b=4.0)
    args = ("-i", str(a), "-i", str(b), "--op", "divide", "--units", "%")
    res = _run(mod, tmp_path / "o.zarr", *args, "--quantity", "rainfall  percent of normal")
    np.testing.assert_allclose(res["tp"].values, 75.0)
    assert res["tp"].attrs["units"] == "%"
    assert res["tp"].attrs["long_name"] == "rainfall percent of normal"
    assert "standard_name" not in res["tp"].attrs


def test_mixed_units_are_converted(mod, tmp_path):
    a, b = _pair(tmp_path, a=6.0, b=0.002, units_b="m")
    res = _run(mod, tmp_path / "o.zarr", "-i", str(a), "-i", str(b), "--op", "add")
    np.testing.assert_allclose(res["tp"].values, 8.0)


def test_constant_rate_times_duration(mod, tmp_path):
    ds = make_gridded(n_time=2, fill=2.0)  # mm day-1
    inp = write_zarr(ds, tmp_path / "r.zarr")
    res = _run(mod, tmp_path / "o.zarr", "-i", str(inp), "--op", "multiply", "--constant", "7 day")
    np.testing.assert_allclose(res["precip"].values, 14.0)
    assert res["precip"].attrs["units"] == "mm"
    scaled = _run(mod, tmp_path / "s.zarr", "-i", str(inp), "--op", "multiply", "--constant", "0.5")
    assert scaled["precip"].attrs["long_name"] == "test quantity"
    assert scaled["precip"].attrs["standard_name"] == "lwe_precipitation_rate"


def test_divide_by_zero_is_nan(mod, tmp_path):
    a, b = _pair(tmp_path, b=0.0)
    res = _run(mod, tmp_path / "o.zarr", "-i", str(a), "-i", str(b), "--op", "divide")
    assert np.isnan(res["tp"].values).all()


def test_absolute_temperatures_cannot_be_added(mod, tmp_path):
    ta = make_gridded(n_time=2, name="t2m", fill=25.0)
    tb = make_gridded(n_time=2, name="t2m", fill=20.0)
    for ds in (ta, tb):
        ds["t2m"].attrs = {"units": "degree_Celsius", "standard_name": "air_temperature"}
    a, b = write_zarr(ta, tmp_path / "ta.zarr"), write_zarr(tb, tmp_path / "tb.zarr")
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path / "x.zarr", "-i", str(a), "-i", str(b), "--op", "add")
    assert exc.value.code == 2


@pytest.mark.parametrize(
    "extra",
    [
        ("--op", "add"),  # one input, no constant
        ("--op", "add", "--constant", "1 mm/day"),  # mm + mm/day
        ("--op", "divide", "--constant", "0"),
        ("--op", "add", "--constant", "banana"),
    ],
)
def test_usage_errors(mod, tmp_path, extra):
    a, _ = _pair(tmp_path)
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path / "o.zarr", "-i", str(a), *extra)
    assert exc.value.code == 2


def test_broadcast_guard(mod, tmp_path):
    a = write_zarr(make_gridded(n_time=2), tmp_path / "a.zarr")
    clim = make_gridded(n_time=2).rename(time="dayofyear").assign_coords(dayofyear=[1, 2])
    b = write_zarr(clim, tmp_path / "b.zarr")
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path / "o.zarr", "-i", str(a), "-i", str(b), "--op", "divide")
    assert exc.value.code == 2


def _total(tmp_path, name, fill, period):
    ds = make_gridded(n_time=2, fill=fill)
    ds["precip"].attrs = {"units": "mm", "aggregation_period": period}
    return str(write_zarr(ds, tmp_path / f"{name}.zarr"))


def test_add_totals_same_period(mod, tmp_path):
    a, b = _total(tmp_path, "a", 1.0, "1 day"), _total(tmp_path, "b", 2.0, "24 hour")
    res = _run(mod, tmp_path / "o.zarr", "-i", a, "-i", b, "--op", "add")
    np.testing.assert_allclose(res["precip"].values, 3.0)
    assert res["precip"].attrs["aggregation_period"] == "1 day"


def test_add_totals_different_periods(mod, tmp_path):
    a, b = _total(tmp_path, "a", 1.0, "1 day"), _total(tmp_path, "b", 2.0, "7 day")
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path / "o.zarr", "-i", a, "-i", b, "--op", "add")
    assert exc.value.code == 2


def _prob(tmp_path, name, fill):
    ds = make_forecast(n_step=2, fill=fill)
    ds["tp"].attrs = {"units": "%", "long_name": "Probability"}
    return str(write_zarr(ds, tmp_path / f"{name}.zarr"))


def test_constant_first_minus_several_inputs(mod, tmp_path):
    above, below = _prob(tmp_path, "above", 30.0), _prob(tmp_path, "below", 25.0)
    args = ("-i", above, "-i", below, "--op", "subtract", "--constant-first")
    res = _run(mod, tmp_path / "o.zarr", *args, "--constant", "100 %")
    np.testing.assert_allclose(res["tp"].values, 45.0)
    assert res["tp"].attrs["units"] == "%"
    frac = _run(mod, tmp_path / "f.zarr", *args, "--constant", "1")
    np.testing.assert_allclose(frac["tp"].values, 0.45)
    assert frac["tp"].attrs["units"] == "1"


def test_three_inputs_add(mod, tmp_path):
    paths = [_prob(tmp_path, n, f) for n, f in (("a", 1.0), ("b", 2.0), ("c", 3.0))]
    res = _run(mod, tmp_path / "o.zarr", *[x for p in paths for x in ("-i", p)], "--op", "add")
    np.testing.assert_allclose(res["tp"].values, 6.0)


def test_constant_first_divide(mod, tmp_path):
    a, _ = _pair(tmp_path, a=4.0)
    res = _run(
        mod,
        tmp_path / "o.zarr",
        "-i",
        str(a),
        "--op",
        "divide",
        "--constant",
        "2 mm",
        "--constant-first",
    )
    np.testing.assert_allclose(res["tp"].values, 0.5)
    assert res["tp"].attrs["units"] == "1"


def test_constant_first_needs_constant(mod, tmp_path):
    a, b = _pair(tmp_path)
    with pytest.raises(SystemExit) as exc:
        _run(
            mod, tmp_path / "o.zarr", "-i", str(a), "-i", str(b), "--op", "add", "--constant-first"
        )
    assert exc.value.code == 2


@pytest.mark.parametrize("constant,value", [("0.4", 2.4), ("40 %", 2.4), ("2", 12.0)])
def test_constant_multiply_keeps_units(mod, tmp_path, constant, value):
    # A weighted model must keep mm so it concatenates with the other models.
    a = write_zarr(make_forecast(n_step=2, fill=6.0), tmp_path / "a.zarr")
    res = _run(mod, tmp_path / "o.zarr", "-i", str(a), "--op", "multiply", "--constant", constant)
    np.testing.assert_allclose(res["tp"].values, value)
    assert res["tp"].attrs["units"] == "mm"


def test_unit_error_names_each_input(mod, tmp_path, capsys):
    a, b = _pair(tmp_path, units_b="K")
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path / "o.zarr", "-i", str(a), "-i", str(b), "--op", "add")
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert f"input 1 ({a}): mm" in err
    assert f"input 2 ({b}): K" in err


def test_divide_by_constant_zero_says_what_to_do(mod, tmp_path, capsys):
    a = write_zarr(make_forecast(n_step=2), tmp_path / "a.zarr")
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path / "o.zarr", "-i", str(a), "--op", "divide", "--constant", "0")
    assert exc.value.code == 2
    assert "leave it out" in capsys.readouterr().err


def test_two_input_subtract_points_to_difference(mod, tmp_path, capsys):
    a, b = _pair(tmp_path)
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path / "o.zarr", "-i", str(a), "-i", str(b), "--op", "subtract")
    assert exc.value.code == 2
    assert "difference" in capsys.readouterr().err


@pytest.mark.parametrize(
    "op,constant",
    [
        ("multiply", "1000"),
        ("divide", "86400"),
        ("multiply", "100"),
        ("multiply", "1000 mm/m"),
        ("subtract", "273.15"),
    ],
)
def test_unit_conversions_point_to_unit_convert(mod, tmp_path, capsys, op, constant):
    a = write_zarr(make_forecast(n_step=2), tmp_path / "a.zarr")
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path / "o.zarr", "-i", str(a), "--op", op, "--constant", constant)
    assert exc.value.code == 2
    assert "unit-convert" in capsys.readouterr().err


@pytest.mark.parametrize("quantity", ["", "  ", "ratio", "Result", "x"])
def test_quantity_must_name_the_result(mod, tmp_path, quantity):
    a, b = _pair(tmp_path)
    with pytest.raises(SystemExit) as exc:
        _run(
            mod,
            tmp_path / "o.zarr",
            "-i",
            str(a),
            "-i",
            str(b),
            "--op",
            "add",
            "--quantity",
            quantity,
        )
    assert exc.value.code == 2


def test_quantity_is_in_history(mod, tmp_path):
    a, b = _pair(tmp_path)
    res = _run(
        mod,
        tmp_path / "o.zarr",
        "-i",
        str(a),
        "-i",
        str(b),
        "--op",
        "add",
        "--quantity",
        "combined model rainfall",
    )
    assert "combined model rainfall" in str(res.attrs.get("weather_skills_history"))
