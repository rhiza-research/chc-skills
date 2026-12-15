"""Correctness tests for analog-screen on synthetic indices and rainfall with known answers."""

import json

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, run_skill, write_zarr

INIT = "2020-10-15"
YEARS = range(1990, 2021)
# RONI-like monthly index: year y has value (y - 2005) / 10 in every month (-1.5..1.4), the
# target 2020 has 1.9 (z about 2.2), so 2019 (1.4), 2018, 2017, 2016 are closest.
RONI = {y: (y - 2005) / 10 for y in YEARS}
RONI[2020] = 1.9


@pytest.fixture(scope="module")
def mod():
    return load_skill("analog-screen", "screen")


def _index_zarr(tmp_path, values=RONI, name="roni", freq="MS", trend=0.0):
    times = pd.date_range("1990-01-01", "2020-12-31", freq=freq)
    data = np.array([values[t.year] + trend * (t.year - 1990) for t in times], dtype=np.float32)
    ds = xr.Dataset(
        {name: ("time", data, {"units": "degree_Celsius"})},
        coords={"time": times},
    )
    return str(write_zarr(ds, tmp_path / f"{name}.zarr"))


def _rain(seed=0, lats=(-1.0, 0.0, 1.0), lons=(35.0, 36.0, 37.0, 38.0), scale=1.0, years=YEARS):
    rng = np.random.default_rng(seed)
    times = pd.DatetimeIndex(
        [d for y in years for d in pd.date_range(f"{y}-08-15", f"{y}-12-15", freq="D")]
    )
    data = rng.gamma(0.8, 4.0, size=(len(times), len(lats), len(lons))).astype(np.float32)
    return xr.Dataset(
        {"precip": (("time", "latitude", "longitude"), data * scale, {"units": "mm day-1"})},
        coords={"time": times, "latitude": list(lats), "longitude": list(lons)},
    )


def _copy_lookback(ds, src_day, dst_day, days=14):
    """Make the rain before dst_day identical to the rain before src_day."""
    src = pd.date_range(pd.Timestamp(src_day) - pd.Timedelta(days=days), periods=days)
    dst = pd.date_range(pd.Timestamp(dst_day) - pd.Timedelta(days=days), periods=days)
    values = ds["precip"].values
    t = ds["time"].to_index()
    values[t.get_indexer(dst)] = values[t.get_indexer(src)]
    return ds


def _run(mod, tmp_path, capsys, *argv):
    out = tmp_path / "scores.zarr"
    run_skill(mod.analog_screen, "--date", INIT, *argv, "-o", str(out))
    return xr.open_zarr(out).load(), capsys.readouterr()


def test_strong_index_keeps_the_closest_years(mod, tmp_path, capsys):
    ds, io = _run(mod, tmp_path, capsys, "--index", _index_zarr(tmp_path), "--keep-years", "4")
    assert io.out.strip() == "2016,2017,2018,2019"
    assert "roni z=" in io.err
    assert ds["kept_by_index"].sel(year=2019).item() == 1
    assert ds["kept_by_index"].sel(year=1995).item() == 0
    assert 2020 not in ds["year"].values  # inside the holdout
    assert ds["roni_z"].attrs["screens"] == 1
    assert ds["roni_z"].attrs["target_z"] > 1
    assert ds.attrs["analog_strong_indices"] == "roni"


def test_weak_index_keeps_every_year(mod, tmp_path, capsys):
    weak = dict(RONI)
    weak[2020] = -0.05  # the history mean: z = 0
    _ds, io = _run(mod, tmp_path, capsys, "--index", _index_zarr(tmp_path, weak))
    assert io.out.strip().split(",") == [str(y) for y in range(1990, 2020)]
    assert "no strong index" in io.err


def test_detrend_removes_a_warming_trend(mod, tmp_path, capsys):
    # A pure trend makes the latest years look closest; detrended, only the signal remains.
    flat = {y: 0.0 for y in YEARS}
    flat[1997] = flat[2015] = 2.0
    flat[2020] = 2.0
    path = _index_zarr(tmp_path, flat, name="west", trend=0.05)
    _, io = _run(mod, tmp_path, capsys, "--index", path, "--keep-years", "2", "--detrend")
    assert io.out.strip() == "1997,2015"


def test_rain_screen_finds_the_copied_lookback(mod, tmp_path, capsys):
    rain = _copy_lookback(_rain(), "2005-10-10", INIT)
    rain_path = str(write_zarr(rain, tmp_path / "rain.zarr"))
    ds, io = _run(
        mod, tmp_path, capsys, "--rain", rain_path, "--emit", "json", "--keep", "5",
    )  # fmt: skip
    result = json.loads(io.out)
    assert result["dates"][0] == "2005-10-10"
    assert len(result["dates"]) == 5
    kept = pd.DatetimeIndex(result["dates"])
    for a in kept:
        assert all(abs((a - b).days) >= 7 for b in kept if b != a)
    best = ds["rain_distance"].where(ds["rank"] == 1, drop=True)
    assert best.values.tolist() == pytest.approx([0.0], abs=1e-5)
    assert set(np.unique(ds["candidate_date"].dt.year.values)) <= set(range(1990, 2021))


def test_rain_after_the_init_is_never_used(mod, tmp_path, capsys):
    rain = _copy_lookback(_rain(), "2005-10-10", INIT)
    first = _run(mod, tmp_path, capsys, "--rain", str(write_zarr(rain, tmp_path / "a.zarr")),
                 "--emit", "dates")[1].out  # fmt: skip
    after = rain["time"].to_index() >= pd.Timestamp(INIT)
    rain["precip"].values[after] = 500.0
    second = _run(mod, tmp_path, capsys, "--rain", str(write_zarr(rain, tmp_path / "b.zarr")),
                  "--emit", "dates")[1].out  # fmt: skip
    assert first == second


def test_max_per_year(mod, tmp_path, capsys):
    rain = _copy_lookback(_rain(), "2005-10-10", INIT)
    _, io = _run(
        mod, tmp_path, capsys, "--rain", str(write_zarr(rain, tmp_path / "r.zarr")),
        "--emit", "dates", "--keep", "40", "--max-per-year", "1",
    )  # fmt: skip
    years = [d[:4] for d in io.out.strip().split(",")]
    assert len(years) == len(set(years)) == 30


def test_index_then_rain_cascade(mod, tmp_path, capsys):
    # The copied look-back is in 2005, which the index screen drops: it must not be chosen.
    rain = _copy_lookback(_rain(), "2005-10-10", INIT)
    _, io = _run(
        mod, tmp_path, capsys, "--index", _index_zarr(tmp_path), "--keep-years", "4",
        "--rain", str(write_zarr(rain, tmp_path / "r.zarr")), "--emit", "json",
    )  # fmt: skip
    result = json.loads(io.out)
    assert set(result["years"]) <= {2016, 2017, 2018, 2019}
    assert "2005-10-10" not in result["dates"]


def test_two_rain_sources_each_on_its_own_climatology(mod, tmp_path, capsys):
    # The preferred source covers 1998 on; the older one is ten times wetter on another grid.
    # Standardizing each against its own climatology still finds the copied look-back.
    new = _copy_lookback(_rain(seed=1, years=range(1998, 2021)), "2005-10-10", INIT)
    old = _rain(seed=2, years=range(1990, 1998), lats=(-1.5, 0.0, 1.5), scale=10.0)
    ds, _io = _run(
        mod, tmp_path, capsys, "--rain", str(write_zarr(new, tmp_path / "new.zarr")),
        "--rain", str(write_zarr(old, tmp_path / "old.zarr")), "--emit", "dates",
    )  # fmt: skip
    src = ds["rain_source"].to_series().groupby(ds["candidate_year"].values).first()
    assert (src.loc[1990:1997] == 2).all()
    assert (src.loc[1998:2019] == 1).all()
    assert ds["rain_distance"].where(ds["rank"] == 1, drop=True).item() == pytest.approx(
        0.0, abs=1e-5
    )


@pytest.mark.parametrize(
    "argv",
    [
        [],  # no inputs
        ["--index-variable", "roni"],  # without --index
        ["--window-days", "-1", "--index", "IDX"],
        ["--index", "IDX", "--index-variable", "nino"],  # unknown variable
        ["--index", "IDX", "--years", "2020"],  # every year inside the holdout
    ],
)
def test_usage_errors_exit_2(mod, tmp_path, capsys, argv):
    path = _index_zarr(tmp_path)
    argv = [path if a == "IDX" else a for a in argv]
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, capsys, *argv)
    assert exc.value.code == 2


def test_no_rain_before_the_init_exits_1(mod, tmp_path, capsys):
    rain = _rain(years=range(1990, 2020))
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, capsys, "--rain", str(write_zarr(rain, tmp_path / "r.zarr")))
    assert exc.value.code == 1


def test_bounded_index_is_dated_by_its_period_end(mod, tmp_path, capsys):
    # RONI-style 3-month seasons labelled at the middle month. For a 2020-10-15 init the ASO
    # value (labelled 2020-09-01) runs to 2020-11-01, after the init: it must not be used.
    times = pd.date_range("1990-01-01", "2020-12-01", freq="MS")
    values = np.array([RONI[t.year] for t in times])
    values[times == pd.Timestamp("2020-08-01")] = 1.9  # JAS, ends 2020-10-01
    values[times == pd.Timestamp("2020-09-01")] = -5.0  # ASO, ends 2020-11-01
    bounds = np.stack([times - pd.DateOffset(months=1), times + pd.DateOffset(months=2)], axis=1)
    ds = xr.Dataset(
        {"roni": ("time", values, {"units": "degree_Celsius"})},
        coords={"time": ("time", times, {"bounds": "time_bounds"}),
                "time_bounds": (("time", "nv"), bounds)},
    )  # fmt: skip
    path = str(write_zarr(ds, tmp_path / "roni_bounds.zarr"))
    out, _ = _run(mod, tmp_path, capsys, "--index", path)
    assert out["roni_z"].attrs["target_value"] == pytest.approx(1.9)
