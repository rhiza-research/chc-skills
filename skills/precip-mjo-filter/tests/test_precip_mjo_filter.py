"""Tests for precip-mjo-filter against a synthetic IMERG record (no network)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, make_forecast, run_skill, write_zarr

LATS = (15.0, 7.5, 0.0, -7.5, -15.0)
LONS = tuple(np.arange(-180.0, 180.0, 1.5))
VAR = "precipitation_surface"
LAST_DAY = pd.Timestamp("2026-02-28")


def _wave(times, lons, k, period):
    """cos(k lon - 2 pi t / period): eastward for k > 0, westward for k < 0, in mm day-1."""
    t = (pd.DatetimeIndex(times) - pd.Timestamp("2000-01-01")).days.values[:, None]
    return 3.0 * np.cos(k * np.deg2rad(np.asarray(lons))[None, :] - 2 * np.pi * t / period)


@pytest.fixture
def mod(monkeypatch):
    m = load_skill("precip-mjo-filter", "precip_mjo_filter")
    calls = []

    def fake_store():
        return None, LAST_DAY

    def fake_block(da, b, n_days, workers):
        calls.append(b)
        lats, lons = m._grid()
        times = pd.date_range(m._block_start(b), periods=n_days, freq="D")
        doy = times.day_of_year.values[:, None, None]
        rng = np.random.default_rng(b)
        x = 5 + 2 * np.cos(2 * np.pi * doy / 365.25) + rng.gamma(1.0, 1.0, (n_days, len(lats), 240))
        x = x + m.TEST_SIGNAL(times, lons)[:, None, :]
        return x.astype(np.float32)

    m.TEST_SIGNAL = lambda times, lons: np.zeros((len(times), len(lons)))
    monkeypatch.setattr(m, "_imerg_store", fake_store)
    monkeypatch.setattr(m, "_read_block", fake_block)
    m.calls = calls
    return m


def _forecast(
    tmp_path, init="2026-03-01", n_step=10, members=3, lats=LATS, lons=LONS, units="kg m-2 s-1"
):
    ds = make_forecast(n_step=n_step, lats=lats, lons=lons, name=VAR, init=init, members=members)
    ds = ds.assign_coords(step=np.array([np.timedelta64(d, "D") for d in range(n_step)]))
    rng = np.random.default_rng(1)
    rate = (5 + rng.gamma(1.0, 1.0, ds[VAR].shape)) / 86400.0
    ds[VAR].values = rate if units == "kg m-2 s-1" else rate * 86400.0
    ds[VAR].attrs = {"units": units}
    return write_zarr(ds, tmp_path / f"fc_{units.replace(' ', '')}.zarr")


def _run(mod, tmp_path, inp, out, *extra, source="dynamical"):
    run_skill(
        mod.precip_mjo_filter,
        "-i",
        str(inp),
        "--obs-source",
        str(source),
        "--obs-cache",
        str(tmp_path / "cache"),
        "--clim-years",
        "2020-2025",
        "--leadin-days",
        "400",
        "--window-before",
        "10",
        "-o",
        str(out),
        *extra,
    )
    return xr.open_zarr(out, consolidated=True)


def test_filters_every_member(mod, tmp_path):
    result = _run(mod, tmp_path, _forecast(tmp_path), tmp_path / "mjo.zarr")
    assert result["precip_mjo"].dims == ("number", "time", "latitude", "longitude")
    assert result["precip_mjo_obs_only"].dims == ("time", "latitude", "longitude")
    assert result["precip_mjo_clim_amp_p90"].dims == ("phase", "longitude")
    assert result["precip_mjo"].attrs["units"] == "mm day-1"
    assert result["precip_mjo"].attrs["amplitude_std_a"] > 0
    assert dict(result.sizes)["number"] == 3
    assert dict(result.sizes)["time"] == 20
    assert int(result.is_forecast.sum()) == 10
    assert result.attrs["forecast_reference_time"] == "2026-03-01"
    anom = result.precip_anomaly.load()
    observed = anom.isel(time=~result.is_forecast.values)
    assert float(abs(observed - observed.isel(number=0)).max()) == 0.0
    # the kg m-2 s-1 forecast was converted to mm day-1: anomalies are O(1), not O(1e-5)
    assert 0.1 < float(abs(anom.isel(time=result.is_forecast.values)).mean()) < 5


@pytest.mark.parametrize(("n_step", "warns"), [(19, True), (20, False)])
def test_short_forecast_warns(mod, tmp_path, capsys, n_step, warns):
    _run(mod, tmp_path, _forecast(tmp_path, n_step=n_step), tmp_path / "mjo.zarr")
    assert (f"only {n_step} whole days" in capsys.readouterr().err) is warns


def test_cache_reused(mod, tmp_path):
    inp = _forecast(tmp_path)
    _run(mod, tmp_path, inp, tmp_path / "a.zarr")
    first = len(mod.calls)
    _run(mod, tmp_path, inp, tmp_path / "b.zarr", "--lat-max", "10")
    # every block is cached, including the partial newest one
    assert len(mod.calls) == first


def test_units_equivalent(mod, tmp_path):
    a = _run(mod, tmp_path, _forecast(tmp_path), tmp_path / "a.zarr")
    b = _run(mod, tmp_path, _forecast(tmp_path, units="mm day-1"), tmp_path / "b.zarr")
    np.testing.assert_allclose(a.precip_mjo.values, b.precip_mjo.values, atol=1e-4)


def test_eastward_wave_kept_westward_removed(mod, tmp_path):
    east = lambda times, lons: _wave(times, lons, 2, 40)
    mod.TEST_SIGNAL = lambda times, lons: east(times, lons) + _wave(times, lons, -2, 40)
    result = _run(mod, tmp_path, _forecast(tmp_path), tmp_path / "w.zarr", "--window-before", "30")
    obs = result.precip_mjo_obs_only.isel(time=~result.is_forecast.values).sel(latitude=0.0)
    truth = east(obs.time.values, obs.longitude.values)
    r = np.corrcoef(obs.values.ravel(), truth.ravel())[0, 1]
    assert r > 0.9
    assert 0.6 < float(obs.std()) / float(truth.std()) < 1.4


def _uniform(times, lons, period=40):
    """The same oscillation at every longitude (zonal wavenumber 0)."""
    t = (pd.DatetimeIndex(times) - pd.Timestamp("2000-01-01")).days.values[:, None]
    return 3.0 * np.cos(2 * np.pi * t / period) + 0 * np.asarray(lons)[None, :]


@pytest.mark.parametrize(
    ("signal", "share", "tight", "k0"),
    [
        ("east", (0.8, None), (0.7, None), (None, 0.1)),
        ("west", (None, -0.8), (None, None), (None, None)),
        ("standing", (-0.3, 0.3), (None, None), (None, 0.1)),
        ("uniform", (None, None), (None, 0.3), (0.8, None)),
    ],
)
def test_mjo_check(mod, tmp_path, capsys, signal, share, tight, k0):
    signals = {
        "east": lambda t, x: _wave(t, x, 2, 40),
        "west": lambda t, x: _wave(t, x, -2, 40),
        "standing": lambda t, x: _wave(t, x, 2, 40) + _wave(t, x, -2, 40),
        "uniform": _uniform,
    }
    mod.TEST_SIGNAL = signals[signal]
    result = _run(
        mod, tmp_path, _forecast(tmp_path, n_step=20), tmp_path / "c.zarr", "--leadin-days", "500"
    )
    err = capsys.readouterr().err
    assert "MJO check, 5S-5N (last 90 observed days" in err
    assert "net eastward" in err
    assert result["precip_mjo_tight_5s5n"].dims == ("number", "time", "longitude")
    assert result["precip_mjo_westward"].dims == result["precip_mjo"].dims
    run = result["mjo_check_net_eastward_5s5n"]
    assert run.dims == ("number", "time", "longitude")
    assert run.attrs["units"] == "mm2 day-2"
    normal = result["mjo_check_net_eastward_normal_5s5n"]
    assert normal.dims == ("time", "longitude")
    assert normal.notnull().all()
    obs = {"time": ~result.is_forecast.values}
    west = float(result["precip_mjo_westward"].isel(obs).sel(latitude=0.0).std())
    east = float(result["precip_mjo"].isel(obs).sel(latitude=0.0).std())
    net = float(result["mjo_check_net_eastward"].sel(check_window="observed").mean())
    if signal == "west":
        assert west > 3 * east
        assert net < -1
        assert float(run.isel(obs).mean()) < -1
    if signal == "east":
        assert east > 3 * west
        assert net > 1
        assert float(run.isel(obs).mean()) > 1
    observed = {
        name: float(result[f"mjo_check_{name}"].sel(check_window="observed").mean())
        for name in ("propagating_share", "tight_ratio", "k0_share")
    }
    for name, (lo, hi) in (
        ("propagating_share", share),
        ("tight_ratio", tight),
        ("k0_share", k0),
    ):
        if lo is not None:
            assert observed[name] > lo, (name, observed)
        if hi is not None:
            assert observed[name] < hi, (name, observed)
    assert result["mjo_check_tight_ratio"].sel(check_window="climate").notnull().all()
    assert result["mjo_check_net_eastward"].sel(check_window="climate").notnull().all()


def test_running_mean(mod):
    x = np.arange(10.0)[:, None]
    out = mod._running_mean(x, 5)
    assert out[5, 0] == pytest.approx(5.0)
    assert out[0, 0] == pytest.approx(1.0)  # one-sided: days 0-2
    assert out[-1, 0] == pytest.approx(8.0)


def test_check_skipped_for_short_forecast(mod, tmp_path):
    result = _run(mod, tmp_path, _forecast(tmp_path), tmp_path / "c.zarr")
    assert result["mjo_check_net_eastward"].sel(check_window="forecast").isnull().all()


@pytest.mark.parametrize("band", ["1-5", "5-1/30-96", "1-5/30-200", "a-b/c-d"])
def test_bad_tight_band(mod, tmp_path, band):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, _forecast(tmp_path), tmp_path / "w.zarr", "--tight-band", band)
    assert exc.value.code == 2


def test_regional_forecast_rejected(mod, tmp_path):
    inp = _forecast(tmp_path, lons=LONS[:60])
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, inp, tmp_path / "w.zarr")
    assert exc.value.code == 2


def test_accumulated_units_rejected(mod, tmp_path):
    inp = _forecast(tmp_path, units="mm")
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, inp, tmp_path / "w.zarr")
    assert exc.value.code == 2


def test_init_beyond_imerg(mod, tmp_path):
    inp = _forecast(tmp_path, init="2026-03-05")  # IMERG ends 2026-02-28
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, inp, tmp_path / "w.zarr")
    assert exc.value.code == 1


def _write_archive(mod, tmp_path, years):
    """Yearly archive files (imerg_late_<YYYY>.nc) built from the fake dynamical record."""
    folder = tmp_path / "archive"
    folder.mkdir()
    obs = mod._read_obs(
        pd.Timestamp(f"{years[0]}-01-01"),
        pd.Timestamp(f"{years[-1]}-12-31"),
        "dynamical",
        tmp_path / "build-cache",
        1,
    )
    for year in years:
        da = obs.sel(time=str(year)).rename("precip")
        da.attrs["units"] = "mm day-1"
        da.to_dataset().to_netcdf(folder / f"imerg_late_{year}.nc", engine="netcdf4")
    return folder


def test_archive_then_dynamical(mod, tmp_path):
    inp = _forecast(tmp_path)
    folder = _write_archive(mod, tmp_path, range(2020, 2026))
    mod.calls.clear()
    a = _run(mod, tmp_path, inp, tmp_path / "a.zarr", source=folder)
    # 2020-2025 come from the archive; only the blocks holding 2026 days are read
    starts = [mod._block_start(b) for b in mod.calls]
    assert starts and min(starts) >= pd.Timestamp("2025-12-01")
    b = _run(mod, tmp_path, inp, tmp_path / "b.zarr")
    np.testing.assert_allclose(a.precip_mjo.values, b.precip_mjo.values, atol=1e-4)


def test_regrids_finer_forecast(mod, tmp_path):
    coarse = xr.open_zarr(
        _forecast(tmp_path, lats=tuple(np.linspace(15, -15, 21))), consolidated=True
    ).load()
    # 0.5 degree cells, each holding the value of the 1.5 degree cell it lies in
    lats = np.arange(15.5, -15.51, -0.5)
    lons = np.arange(-180.0, 180.0, 0.5)
    ilat = np.clip(np.round((15 - lats) / 1.5).astype(int), 0, 20)
    ilon = np.round((lons + 180) / 1.5).astype(int) % 240
    fine = coarse[VAR].values[..., ilat, :][..., ilon]
    fine_ds = xr.Dataset(
        {VAR: (coarse[VAR].dims, fine, coarse[VAR].attrs)},
        coords={
            "time": coarse.time,
            "step": coarse.step,
            "number": coarse.number,
            "latitude": lats,
            "longitude": lons,
        },
    )
    a = _run(mod, tmp_path, write_zarr(coarse, tmp_path / "c.zarr"), tmp_path / "a.zarr")
    b = _run(mod, tmp_path, write_zarr(fine_ds, tmp_path / "f.zarr"), tmp_path / "b.zarr")
    assert a.attrs["forecast_regridding"] == "input on the 1.5 degree grid"
    assert b.attrs["forecast_regridding"].startswith("area-averaged from a 0.5 degree")
    np.testing.assert_allclose(a.precip_mjo.values, b.precip_mjo.values, atol=1e-4)


def test_six_hourly_12utc_init(mod, tmp_path):
    daily = xr.open_zarr(_forecast(tmp_path), consolidated=True).load()  # 03-01 00 UTC, 10 days
    x = daily[VAR].values
    # 6-hourly from 02-28 12 UTC: two steps on 02-28, then four per day whose mean is the
    # daily value
    wiggle = np.tile([1.0, -1.0, 2.0, -2.0], 10) / 86400.0
    six = np.repeat(x, 4, axis=1) + wiggle[None, :, None, None]
    six = np.concatenate([np.repeat(x[:, :1], 2, axis=1), six], axis=1)
    six_ds = xr.Dataset(
        {VAR: (daily[VAR].dims, six, daily[VAR].attrs)},
        coords={
            "time": np.datetime64("2026-02-28T12:00", "ns"),
            "step": (np.arange(42) * np.timedelta64(6, "h")).astype("timedelta64[ns]"),
            "number": daily.number,
            "latitude": daily.latitude,
            "longitude": daily.longitude,
        },
    )
    a = _run(mod, tmp_path, write_zarr(daily, tmp_path / "d.zarr"), tmp_path / "a.zarr")
    b = _run(mod, tmp_path, write_zarr(six_ds, tmp_path / "s.zarr"), tmp_path / "b.zarr")
    assert b.attrs["forecast_reference_time"] == "2026-02-28T12:00"
    assert b.attrs["first_forecast_day"] == "2026-03-01"
    assert int(b.is_forecast.sum()) == 10
    np.testing.assert_allclose(a.precip_mjo.values, b.precip_mjo.values, atol=1e-4)


def test_bias_correct_rejects_other_models(mod, tmp_path):
    ds = xr.open_zarr(_forecast(tmp_path), consolidated=True).load()
    ds.attrs["weather_skills_source"] = "dynamical:noaa-gefs-forecast-35-day"
    inp = write_zarr(ds, tmp_path / "gefs.zarr")
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, inp, tmp_path / "w.zarr", "--bias-correct")
    assert exc.value.code == 2
