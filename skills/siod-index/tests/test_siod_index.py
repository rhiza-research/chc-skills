"""Tests for siod-index (synthetic data; NOAA PSL reads are mocked)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, run_skill, write_zarr


@pytest.fixture(scope="module")
def mod():
    return load_skill("siod-index", "siod")


def _grid(west=1.0, east=-0.5, other=9.0, extra_dims=None):
    """Anomaly grid over 45S-15N, 40E-110E with constant values in each box."""
    lats = np.arange(-44.875, 15, 0.25)
    lons = np.arange(40.125, 110, 0.25)
    la, lo = np.meshgrid(lats, lons, indexing="ij")
    field = np.full(la.shape, other)
    field[(la >= -37) & (la <= -27) & (lo >= 55) & (lo <= 65)] = west
    field[(la >= -28) & (la <= -18) & (lo >= 90) & (lo <= 100)] = east
    dims, coords = ["latitude", "longitude"], {"latitude": lats, "longitude": lons}
    for name, size in (extra_dims or {}).items():
        field = np.broadcast_to(field, (size, *field.shape)).copy()
        dims.insert(0, name)
        coords[name] = (
            np.arange(size) if name == "number" else np.arange(size) * np.timedelta64(30, "D")
        )
    ds = xr.Dataset({"sst_anomaly": (dims, field)}, coords=coords)
    ds["sst_anomaly"].attrs["units"] = "degree_Celsius"
    return ds


def _run(mod, tmp_path, *argv, ds=None, name="out"):
    args = []
    if ds is not None:
        p = tmp_path / f"{name}_in.zarr"
        write_zarr(ds, p)
        args = ["-i", str(p)]
    out = tmp_path / f"{name}.zarr"
    run_skill(mod.siod_index, *args, "-o", str(out), *argv)
    return xr.open_zarr(out).load()


# ---------------------------------------------------------------- grid mode


def test_grid_mode_takes_west_minus_east(mod, tmp_path):
    out = _run(mod, tmp_path, "-v", "sst_anomaly", ds=_grid())
    assert float(out["siod"]) == pytest.approx(1.5)
    assert float(out["west_anomaly"]) == pytest.approx(1.0)
    assert float(out["east_anomaly"]) == pytest.approx(-0.5)
    assert float(out["siod_std"]) == pytest.approx(1.5 / 0.70)
    assert int(out["siod_phase"]) == 1
    assert out.attrs["siod_sd"] == 0.7


def test_grid_mode_keeps_forecast_dims_and_uses_sd(mod, tmp_path):
    ds = _grid(west=-0.2, east=0.2, extra_dims={"step": 3, "number": 4})
    out = _run(mod, tmp_path, "-v", "sst_anomaly", "--sd", "0.5", ds=ds)
    assert set(out["siod"].dims) == {"number", "step"}
    np.testing.assert_allclose(out["siod_std"], -0.8)
    assert (out["siod_phase"] == -1).all()


def test_lat_weighting_changes_a_gradient(mod, tmp_path):
    ds = _grid()
    lat = ds["latitude"]
    ds["sst_anomaly"] = ds["sst_anomaly"] + 0.1 * (lat + 30)
    plain = _run(mod, tmp_path, "-v", "sst_anomaly", ds=ds, name="plain")
    weighted = _run(mod, tmp_path, "-v", "sst_anomaly", "--lat-weighted", ds=ds, name="wt")
    assert float(plain["siod"]) != pytest.approx(float(weighted["siod"]), abs=1e-4)
    assert weighted.attrs["siod_box_mean"].startswith("cos")


def test_grid_without_a_box_exits(mod, tmp_path, capsys):
    ds = _grid().sel(longitude=slice(40, 80))
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, "-v", "sst_anomaly", ds=ds)
    assert exc.value.code == 2
    assert "east box" in capsys.readouterr().err


def test_unknown_variable_and_missing_variable_exit(mod, tmp_path):
    for argv in (["-v", "nope"], []):
        with pytest.raises(SystemExit) as exc:
            _run(mod, tmp_path, *argv, ds=_grid())
        assert exc.value.code == 2


# ---------------------------------------------------------------- observed mode


def _fake_sst(bbox, seed):
    times = pd.date_range("1981-09-01", "2026-11-01", freq="MS")
    north, west, south, east = bbox
    lats = np.arange(south + 0.125, north, 0.25)
    lons = np.arange(west + 0.125, east, 0.25)
    rng = np.random.default_rng(seed)
    cycle = 3 * np.cos(2 * np.pi * (times.month.values - 2) / 12)
    noise = rng.normal(0, 0.5, len(times))
    data = (20 + cycle + noise)[:, None, None] + np.zeros((len(lats), len(lons)))
    return xr.DataArray(
        data.astype("float32"),
        dims=("time", "lat", "lon"),
        coords={"time": times, "lat": lats, "lon": lons},
    )


@pytest.fixture
def fake_psl(mod, monkeypatch):
    calls = []

    def read(bbox):
        calls.append(bbox)
        return _fake_sst(bbox, seed=0 if bbox == mod.WEST_BBOX else 1)

    monkeypatch.setattr(mod, "_read_box", read)
    return calls


def test_observed_mode_anomalies_and_standardisation(mod, tmp_path, fake_psl):
    out = _run(mod, tmp_path)
    assert len(fake_psl) == 2
    west = _fake_sst(mod.WEST_BBOX, 0).mean(("lat", "lon")).to_series()
    east = _fake_sst(mod.EAST_BBOX, 1).mean(("lat", "lon")).to_series()
    ref = west["1991":"2020"].groupby(west["1991":"2020"].index.month).mean()
    w_anom = west - ref.reindex(west.index.month).values
    np.testing.assert_allclose(out["west_anomaly"], w_anom, atol=1e-4)
    e_ref = east["1991":"2020"].groupby(east["1991":"2020"].index.month).mean()
    e_anom = east - e_ref.reindex(east.index.month).values
    np.testing.assert_allclose(out["siod"], w_anom - e_anom, atol=1e-4)
    siod = out["siod"].to_series()
    sd = siod["1991":"2020"].std(ddof=1)
    np.testing.assert_allclose(out["siod_std"], siod / sd, atol=1e-5)
    assert out.attrs["siod_sd"] == pytest.approx(sd, abs=1e-4)
    three = out["siod_std_3mo"].values
    assert np.isnan(three[0]) and np.isnan(three[-1])
    assert three[1] == pytest.approx(out["siod_std"].values[:3].mean(), abs=1e-5)
    assert out.attrs["weather_skills_source"] == "oisst"
    assert out["time_bounds"].values[0, 1] == np.datetime64("1981-10-01")


def test_reference_and_time_window(mod, tmp_path, fake_psl):
    a = _run(mod, tmp_path, name="a")
    b = _run(
        mod,
        tmp_path,
        "--reference",
        "1982-2010",
        "--start-time",
        "2020-01-01",
        "--end-time",
        "2020-12-31",
        name="b",
    )
    assert b.sizes["time"] == 12
    assert b.attrs["siod_reference_period"] == "1982-2010"
    sel = a["siod"].sel(time=slice("2020-01", "2020-12"))
    assert not np.allclose(sel, b["siod"])


def test_reference_outside_record_exits(mod, tmp_path, fake_psl):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, "--reference", "1971-2000")
    assert exc.value.code == 2


def test_event_needs_a_long_enough_run(mod):
    v = np.array([0.5, 1.2, 1.3, 1.1, 0.2, -1.5, -1.6, 0.0, np.nan, 1.5, 1.5, 1.5])
    np.testing.assert_array_equal(
        mod.run_lengths_flag(v, 1.0, 3), [0, 1, 1, 1, 0, 0, 0, 0, 0, 1, 1, 1]
    )
    np.testing.assert_array_equal(
        mod.run_lengths_flag(v, 1.0, 2), [0, 1, 1, 1, 0, -1, -1, 0, 0, 1, 1, 1]
    )
