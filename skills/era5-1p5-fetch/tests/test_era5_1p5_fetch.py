"""Correctness tests for era5-1p5-fetch (no network: the store is replaced by a synthetic one)."""

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, run_skill

LONS = [0.0, 90.0, 180.0, 270.0]
LATS = [-30.0, 0.0, 30.0]
LEVELS = [200, 850]
DAYS = pd.date_range("2020-01-01", "2021-12-31", freq="D")


@pytest.fixture(scope="module")
def mod():
    return load_skill("era5-1p5-fetch", "fetch")


def _store():
    """A tiny copy of WeatherBench2's daily store layout: (time, [level,] longitude, latitude)."""
    nt, nlon, nlat = len(DAYS), len(LONS), len(LATS)
    # value = 1000 * day index + 10 * lon index + lat index, so selections can be checked
    base = (
        1000.0 * np.arange(nt)[:, None, None]
        + 10.0 * np.arange(nlon)[None, :, None]
        + np.arange(nlat)[None, None, :]
    )
    surface = ("time", "longitude", "latitude")
    level = ("time", "level", "longitude", "latitude")
    on_levels = np.stack([base, base + 0.5], axis=1)

    def var(dims, data, units, long_name):
        return xr.Variable(dims, data.astype(np.float32), {"units": units, "long_name": long_name})

    ds = xr.Dataset(
        {
            "mean_top_net_long_wave_radiation_flux": var(
                surface, -base, "W m**-2", "Mean top net long-wave radiation flux"
            ),
            "total_column_water": var(surface, base, "kg m**-2", "Total column water"),
            "sea_surface_temperature": var(
                surface, base * 0 + 300.15, "K", "Sea surface temperature"
            ),
            "2m_temperature_max": var(surface, base * 0 + 280.15, "K", "2 metre temperature"),
            "mean_sea_level_pressure": var(
                surface, base * 0 + 101325.0, "Pa", "Mean sea level pressure"
            ),
            "sea_ice_cover": var(surface, base * 0, "(0 - 1)", "Sea ice area fraction"),
            "total_precipitation_24hr": var(surface, base * 0 + 0.005, "m", "Total precipitation"),
            "u_component_of_wind": var(level, on_levels, "m s**-1", "U component of wind"),
        },
        coords={"time": DAYS.values, "longitude": LONS, "latitude": LATS, "level": LEVELS},
    )
    return ds


@pytest.fixture
def store(mod, monkeypatch):
    ds = _store()

    def fake_open(state):
        state["ds"] = ds
        return ds

    monkeypatch.setattr(mod, "_open_store", fake_open)
    return ds


@pytest.fixture
def no_store(mod, monkeypatch):
    def fail(state):
        raise AssertionError("the store must not be opened")

    monkeypatch.setattr(mod, "_open_store", fail)


def _run(mod, tmp_path, *argv):
    out = tmp_path / "out.zarr"
    run_skill(mod.fetch, *argv, "-o", str(out))
    return xr.open_zarr(out)


def test_windows_repeat_over_years_and_layout(mod, store, tmp_path):
    ds = _run(
        mod,
        tmp_path,
        "--window",
        "2020-12-30/2021-01-02",
        "--years",
        "2020",
        "-v",
        "olr",
        "-v",
        "tcw",
    )
    assert list(ds.time.dt.strftime("%Y-%m-%d").values) == [
        "2020-12-30", "2020-12-31", "2021-01-01", "2021-01-02",
    ]  # fmt: skip
    tcw = ds["total_column_water"]
    assert tcw.dims == ("time", "latitude", "longitude")
    assert list(ds.longitude.values) == [-180.0, -90.0, 0.0, 90.0]
    assert list(ds.latitude.values) == LATS
    # 2020-12-30 is day index 364; longitude -180 is the store's 180 (index 2); latitude 30 is index 2
    assert float(tcw.isel(time=0).sel(latitude=30.0, longitude=-180.0)) == 364 * 1000 + 20 + 2
    assert tcw.dtype == np.float32
    assert tcw.attrs["units"] == "kg m-2"
    assert tcw.attrs["cell_methods"] == "time: mean"
    assert ds["mean_top_net_long_wave_radiation_flux"].attrs["units"] == "W m-2"
    assert float(ds["mean_top_net_long_wave_radiation_flux"].max()) <= 0  # net downward, unchanged
    assert ds.attrs["weather_skills_source"] == "weatherbench2-era5-daily"
    assert ds["total_column_water"].attrs["data_interval"] == "1 day"


def test_start_end_and_units(mod, store, tmp_path):
    ds = _run(
        mod, tmp_path, "--start-time", "2020-03-01", "--end-time", "2020-03-02",
        "-v", "sst", "-v", "2m_temperature_max", "-v", "msl", "-v", "sea_ice_cover",
    )  # fmt: skip
    assert ds.sizes["time"] == 2
    sst = ds["sea_surface_temperature"]
    assert sst.attrs["units"] == "degree_Celsius"
    assert np.allclose(sst.values, 27.0)
    assert sst.attrs["standard_name"] == "sea_surface_temperature"
    tmax = ds["2m_temperature_max"]
    assert tmax.attrs["cell_methods"] == "time: maximum"
    assert tmax.attrs["standard_name"] == "air_temperature"
    assert np.allclose(tmax.values, 7.0)
    msl = ds["mean_sea_level_pressure"]
    assert msl.attrs["units"] == "hPa"
    assert np.allclose(msl.values, 1013.25)
    assert ds["sea_ice_cover"].attrs["units"] == "1"
    assert "level" not in ds.coords


def test_bbox_crossing_the_antimeridian(mod, store, tmp_path):
    ds = _run(
        mod, tmp_path, "--start-time", "2020-01-01", "--end-time", "2020-01-01",
        "--bbox", "10/170/-40/-100", "-v", "tcw",
    )  # fmt: skip
    assert list(ds.longitude.values) == [-180.0]
    assert list(ds.latitude.values) == [-30.0, 0.0]


def test_levels_are_selected_and_ordered(mod, store, tmp_path):
    ds = _run(
        mod, tmp_path, "--start-time", "2020-01-01", "--end-time", "2020-01-03",
        "-v", "u", "-v", "olr", "--level", "200", "--level", "850",
    )  # fmt: skip
    u = ds["u_component_of_wind"]
    assert u.dims == ("time", "level", "latitude", "longitude")
    assert list(ds.level.values) == [850, 200]
    assert ds.level.attrs["units"] == "hPa"
    assert float(u.sel(level=850).isel(time=0, latitude=0, longitude=2)) == 0.5
    assert ds["mean_top_net_long_wave_radiation_flux"].dims == ("time", "latitude", "longitude")
    assert u.attrs["units"] == "m s-1"


def test_days_outside_the_store_are_dropped(mod, store, tmp_path, capsys):
    ds = _run(mod, tmp_path, "--start-time", "2021-12-30", "--end-time", "2022-01-05", "-v", "tcw")
    assert ds.sizes["time"] == 2
    assert "requested days are outside the store" in capsys.readouterr().err


def test_no_day_in_the_store_exits_1(mod, store, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, "--start-time", "2023-02-01", "--end-time", "2023-02-05", "-v", "tcw")
    assert exc.value.code == 1


@pytest.mark.parametrize(
    "argv",
    [
        ["-v", "tp_nonexistent"],  # unknown
        ["-v", "olr", "--level", "850"],  # --level without a level field
        ["-v", "u", "--level", "500"],  # level not in the store
    ],
)
def test_bad_variables_and_levels_exit_2(mod, store, tmp_path, argv):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, "--start-time", "2020-01-01", "--end-time", "2020-01-02", *argv)
    assert exc.value.code == 2


@pytest.mark.parametrize(
    "argv",
    [
        ["--start-time", "2020-01-01", "--end-time", "2020-01-02"],  # no -v
        ["-v", "tcw"],  # no time
        ["-v", "tcw", "--window", "2020-01-05/2020-01-02"],  # reversed window
        ["-v", "tcw", "--window", "2020-01-01"],  # malformed window
        ["-v", "tcw", "--window", "2020-01-01/2020-01-02", "--years", "2010-2005"],
        ["-v", "tcw", "--window", "2020-01-01/2020-01-02", "--workers", "0"],
    ],
)
def test_usage_errors_exit_2_before_the_store(mod, no_store, tmp_path, argv):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, *argv)
    assert exc.value.code == 2


def test_probe_latest(mod, store, capsys):
    run_skill(mod.fetch, "--probe-latest")
    assert capsys.readouterr().out.strip() == "2021-12-31"


@pytest.mark.parametrize("name", ["precip", "tp", "total_precipitation_24hr"])
def test_precip_is_a_daily_rate_in_mm(mod, store, tmp_path, name):
    ds = _run(mod, tmp_path, "--start-time", "2020-03-01", "--end-time", "2020-03-02", "-v", name)
    assert list(ds.data_vars) == ["precip"]
    tp = ds["precip"]
    assert tp.attrs["units"] == "mm day-1"
    assert tp.attrs["standard_name"] == "lwe_precipitation_rate"
    assert tp.attrs["cell_methods"] == "time: mean"
    assert np.allclose(tp.values, 5.0)  # 0.005 m in the day


def test_list_variables(mod, store, capsys):
    run_skill(mod.fetch, "--list-variables")
    out = capsys.readouterr().out
    assert "total_column_water (-v tcw)" in out
    assert "total_precipitation_24hr (-v precip)" in out
    assert "850" in out


def test_shift_to_year_feb_29(mod):
    start, end = mod._parse_window("2020-02-29/2020-03-02")
    assert mod._shift_to_year(start, end, 2021) == (
        pd.Timestamp("2021-02-28"),
        pd.Timestamp("2021-03-02"),
    )
