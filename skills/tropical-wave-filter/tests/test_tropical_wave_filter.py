"""Tests for tropical-wave-filter on synthetic IMERG and ERA5 records (no network)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, make_forecast, run_skill, write_era5_archive, write_zarr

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
    m = load_skill("tropical-wave-filter", "tropical_wave_filter")
    calls = []

    def fake_store():
        return None, LAST_DAY

    def fake_block(da, b, n_days, workers, extent):
        calls.append((b, extent))
        # drawn on the widest grid, so every extent sees the same values in the same cells
        lats, lons = m._grid(max(m.IMERG_LAT_EXTENTS))
        times = pd.date_range(m._block_start(b), periods=n_days, freq="D")
        doy = times.day_of_year.values[:, None, None]
        rng = np.random.default_rng(b)
        x = 5 + 2 * np.cos(2 * np.pi * doy / 365.25) + rng.gamma(1.0, 1.0, (n_days, len(lats), 240))
        x = x + m.TEST_SIGNAL(times, lons)[:, None, :]
        return x[:, np.abs(lats) <= extent + 1e-6].astype(np.float32)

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
        mod.tropical_wave_filter,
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
        "--waves",
        "mjo",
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


def _write_archive(mod, tmp_path, years, extent=30.0):
    """Yearly archive files (imerg_late_<YYYY>.nc) built from the fake dynamical record, out to
    `extent` degrees of latitude (30: the current archive; 15: copies from before 2026-12-21)."""
    folder = tmp_path / f"archive{int(extent)}"
    folder.mkdir()
    obs = mod._read_imerg(
        pd.Timestamp(f"{years[0]}-01-01"),
        pd.Timestamp(f"{years[-1]}-12-31"),
        "dynamical",
        tmp_path / "build-cache",
        1,
        extent,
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
    # 2020-2025 come from the 30S-30N archive; only the blocks holding 2026 days are read,
    # and only out to 15 degrees (the default --lat-max)
    starts = [mod._block_start(b) for b, _ in mod.calls]
    assert starts and min(starts) >= pd.Timestamp("2025-12-01")
    assert {extent for _, extent in mod.calls} == {15.0}
    b = _run(mod, tmp_path, inp, tmp_path / "b.zarr")
    np.testing.assert_allclose(a.precip_mjo.values, b.precip_mjo.values, atol=1e-4)


WIDE_LATS = tuple(np.linspace(31.5, -31.5, 15))


def test_precip_lat_max_30(mod, tmp_path):
    inp = _forecast(tmp_path, lats=WIDE_LATS)
    folder = _write_archive(mod, tmp_path, range(2020, 2026))
    mod.calls.clear()
    wide = _run(mod, tmp_path, inp, tmp_path / "wide.zarr", "--lat-max", "30", source=folder)
    assert float(wide.latitude.min()) == -30.0 and float(wide.latitude.max()) == 30.0
    assert {extent for _, extent in mod.calls} == {30.0}
    # the filter works row by row, so the rows within 15 degrees match a --lat-max 15 run
    narrow = _run(mod, tmp_path, inp, tmp_path / "narrow.zarr", source=folder)
    np.testing.assert_allclose(
        wide.precip_mjo.sel(latitude=narrow.latitude).values,
        narrow.precip_mjo.values,
        atol=1e-4,
    )


def test_old_15_degree_archive(mod, tmp_path):
    """A 15S-15N archive still serves --lat-max 15 or less; a wider run exits 1."""
    folder = _write_archive(mod, tmp_path, range(2020, 2026), extent=15.0)
    _run(mod, tmp_path, _forecast(tmp_path), tmp_path / "a.zarr", source=folder)
    with pytest.raises(SystemExit) as exc:
        _run(
            mod,
            tmp_path,
            _forecast(tmp_path, lats=WIDE_LATS),
            tmp_path / "b.zarr",
            "--lat-max",
            "20",
            source=folder,
        )
    assert exc.value.code == 1


def test_spike_masked_and_filled(mod, tmp_path):
    """A daily mean above IMERG_MAX_RATE (a retrieval spike) is treated as missing: a run on an
    archive holding one matches a run with that cell NaN, and the NaN is interpolated."""
    inp = _forecast(tmp_path)
    folder = _write_archive(mod, tmp_path, range(2020, 2026))
    path = folder / "imerg_late_2023.nc"
    with xr.open_dataset(path) as f:
        ds = f.load()
    out = {}
    for name, value in (("spike", 3384.0), ("nan", np.nan)):
        ds.precip.loc[{"time": "2023-06-15", "latitude": 0.0, "longitude": 30.0}] = value
        ds.to_netcdf(path, engine="netcdf4")
        (tmp_path / name).mkdir()
        out[name] = _run(mod, tmp_path / name, inp, tmp_path / f"{name}.zarr", source=folder)
    assert np.isfinite(out["nan"].precip_mjo.values).all()
    np.testing.assert_allclose(
        out["spike"].precip_mjo.values, out["nan"].precip_mjo.values, atol=1e-5
    )


def test_narrow_cached_archive_downloaded_again(mod, tmp_path, monkeypatch):
    """A cached 15S-15N year is downloaded again once when a run needs 30S-30N."""
    old = _write_archive(mod, tmp_path, [2020], extent=15.0)
    new = _write_archive(mod, tmp_path, [2020], extent=30.0)
    forced = []

    def fake_download(source, name, cache_dir, complete_after, force=False):
        forced.append(force)
        return (new if force else old) / name

    monkeypatch.setattr(mod, "_download", fake_download)
    parts = mod._read_imerg_archive(
        "https://example.invalid/imerg",
        pd.Timestamp("2020-01-01"),
        pd.Timestamp("2020-12-31"),
        tmp_path / "cache",
        30.0,
    )
    assert forced == [False, True]
    assert float(parts[0].latitude.min()) == -30.0 and float(parts[0].latitude.max()) == 30.0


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


# ---------------------------------------------------------------------------
# OLR (ERA5 archive)
# ---------------------------------------------------------------------------

OLR_VAR = "net_long_wave_radiation_flux_top_of_atmosphere"
OLR_LATS = tuple(np.linspace(-15.0, 15.0, 21))


@pytest.fixture(scope="module")
def olr_mod():
    return load_skill("tropical-wave-filter", "tropical_wave_filter")


@pytest.fixture(scope="module")
def era5(tmp_path_factory):
    return write_era5_archive(
        tmp_path_factory.mktemp("era5"), OLR_LATS, LONS, end="2026-02-28", start_year=2019
    )


def _olr_forecast(tmp_path, init="2026-03-01", n_step=10, lons=LONS, units="W m-2"):
    ds = make_forecast(n_step=n_step, lats=LATS, lons=lons, name=OLR_VAR, init=init, members=3)
    ds = ds.assign_coords(step=np.array([np.timedelta64(d, "D") for d in range(n_step)]))
    rng = np.random.default_rng(1)
    ds[OLR_VAR].values = -(240 + rng.normal(0, 10, ds[OLR_VAR].shape))  # negative upward
    ds[OLR_VAR].attrs = {"units": units}
    return write_zarr(ds, tmp_path / "olr.zarr")


def _run_olr(mod, era5, inp, out, *extra):
    run_skill(
        mod.tropical_wave_filter,
        "-i",
        str(inp),
        "--obs-source",
        str(era5),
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


def test_olr_all_waves(olr_mod, era5, tmp_path):
    result = _run_olr(olr_mod, era5, _olr_forecast(tmp_path), tmp_path / "waves.zarr")
    assert result.attrs["field"] == "olr"
    assert result.attrs["era5t_gap_days"] == 0
    for w in ("low", "mjo", "kelvin", "er", "mrg_td"):
        assert result[f"olr_{w}"].dims == ("number", "time", "latitude", "longitude")
        assert result[f"olr_{w}_obs_only"].dims == ("time", "latitude", "longitude")
        assert result[f"olr_{w}_clim_amp_p90"].dims == ("phase", "longitude")
        assert result[f"olr_{w}"].attrs["units"] == "W m-2"
        assert result[f"olr_{w}"].attrs["amplitude_std_a"] > 0
    assert result["mjo_check_net_eastward_5s5n"].attrs["units"] == "W2 m-4"
    assert "olr_mjo_westward" in result
    assert list(result.latitude.values) == sorted(result.latitude.values)
    anom = result.olr_anomaly.load()
    # the net flux was sign-flipped to OLR: anomalies are small, not ~ -480 W m-2
    assert float(abs(anom.isel(time=result.is_forecast.values).mean())) < 20


def test_olr_wave_subset_without_check(olr_mod, era5, tmp_path):
    result = _run_olr(
        olr_mod, era5, _olr_forecast(tmp_path), tmp_path / "w.zarr", "--waves", "kelvin"
    )
    assert "olr_kelvin" in result and "olr_mjo" not in result
    assert not any(name.startswith("mjo_check") for name in result.data_vars)
    assert "check_window" not in result.coords


def test_olr_lat_max_30(olr_mod, tmp_path):
    lats = tuple(np.linspace(-30.0, 30.0, 41))
    folder = write_era5_archive(tmp_path / "era5", lats, LONS, end="2026-02-28", start_year=2023)
    ds = xr.open_zarr(_olr_forecast(tmp_path), consolidated=True).load()
    ds = ds.interp(latitude=np.linspace(-31.5, 31.5, 43), kwargs={"fill_value": "extrapolate"})
    inp = write_zarr(ds, tmp_path / "wide.zarr")
    result = _run_olr(
        olr_mod,
        folder,
        inp,
        tmp_path / "w.zarr",
        "--waves",
        "kelvin",
        "--lat-max",
        "30",
        "--clim-years",
        "2023-2026",
    )
    assert float(result.latitude.max()) == 30.0


def test_precip_lat_max_above_30_rejected(mod, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, _forecast(tmp_path), tmp_path / "w.zarr", "--lat-max", "31")
    assert exc.value.code == 2


def test_olr_regional_rejected(olr_mod, era5, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run_olr(olr_mod, era5, _olr_forecast(tmp_path, lons=LONS[:60]), tmp_path / "w.zarr")
    assert exc.value.code == 2


def test_olr_accumulated_rejected(olr_mod, era5, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run_olr(olr_mod, era5, _olr_forecast(tmp_path, units="J m-2"), tmp_path / "w.zarr")
    assert exc.value.code == 2


def test_field_mismatch_rejected(olr_mod, era5, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run_olr(olr_mod, era5, _olr_forecast(tmp_path), tmp_path / "w.zarr", "--field", "precip")
    assert exc.value.code == 2


def test_olr_init_far_beyond_archive(olr_mod, era5, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run_olr(olr_mod, era5, _olr_forecast(tmp_path, init="2026-04-01"), tmp_path / "w.zarr")
    assert exc.value.code == 1


def test_olr_era5t_gap_filled(olr_mod, era5, tmp_path, monkeypatch):
    def fake_gap(field, days, lats, lons):
        return [(np.full((len(lats), len(lons)), 240.0), 1) for _ in days]

    monkeypatch.setattr(olr_mod, "_gap_forecasts", fake_gap)
    inp = _olr_forecast(tmp_path, init="2026-03-05")  # ERA5 ends 2026-02-28
    result = _run_olr(olr_mod, era5, inp, tmp_path / "g.zarr", "--waves", "kelvin")
    assert result.attrs["era5t_gap_days"] == 4


# ---------------------------------------------------------------------------
# Winds (ERA5 30S-30N wind archive)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def wind_archive(tmp_path_factory):
    """Synthetic era5_wind_30S30N_<YYYY>.nc files, 2019-01-01..2026-02-28."""
    folder = tmp_path_factory.mktemp("era5_wind")
    rng = np.random.default_rng(3)
    lats = np.linspace(30.0, -30.0, 41)
    lons = np.asarray(LONS)
    for year in range(2019, 2027):
        times = pd.date_range(f"{year}-01-01", min(pd.Timestamp(f"{year}-12-31"), LAST_DAY))
        season = np.cos(2 * np.pi * times.day_of_year.values / 365.25)[:, None, None]
        shape = (len(times), len(lats), len(lons))
        data = {
            name: (
                ("time", "latitude", "longitude"),
                (mean + 2 * season + rng.normal(0, scale, shape)).astype("float32"),
                {"units": "m s-1"},
            )
            for name, mean, scale in (("u850", -3.0, 3.0), ("u200", 5.0, 8.0), ("v850", 0.0, 3.0))
        }
        xr.Dataset(data, coords={"time": times, "latitude": lats, "longitude": lons}).to_netcdf(
            folder / f"era5_wind_30S30N_{year}.nc"
        )
    return folder


def _wind_forecast(tmp_path, n_step=11, step_hours=24):
    """ECMWF-like pressure-level winds: 00 UTC instants from step 0, levels 850 and 200."""
    steps = np.arange(n_step) * np.timedelta64(step_hours, "h")
    rng = np.random.default_rng(5)
    shape = (3, n_step, 2, len(LATS), len(LONS))
    ds = xr.Dataset(
        {
            "wind_u": (
                ("number", "step", "pressure_level", "latitude", "longitude"),
                rng.normal(0, 4, shape),
                {"units": "m s-1"},
            ),
            "wind_v": (
                ("number", "step", "pressure_level", "latitude", "longitude"),
                rng.normal(0, 3, shape),
                {"units": "m s-1"},
            ),
        },
        coords={
            "time": np.datetime64("2026-03-01T00:00", "ns"),
            "step": steps.astype("timedelta64[ns]"),
            "number": np.arange(3),
            "pressure_level": [850, 200],
            "latitude": np.asarray(LATS),
            "longitude": np.asarray(LONS),
        },
    )
    return write_zarr(ds, tmp_path / "wind.zarr")


@pytest.mark.parametrize("field", ["u850", "u200", "v850"])
def test_wind_fields(olr_mod, wind_archive, tmp_path, capsys, field):
    result = _run_olr(
        olr_mod,
        wind_archive,
        _wind_forecast(tmp_path),
        tmp_path / f"{field}.zarr",
        "--field",
        field,
        "--waves",
        "mjo",
        "--waves",
        "kelvin",
    )
    assert "instantaneous winds" in capsys.readouterr().err
    assert result.attrs["field"] == field
    assert result.attrs["era5t_gap_days"] == 0
    assert result.attrs["first_forecast_day"] == "2026-03-01"
    assert int(result.is_forecast.sum()) == 10  # 11 midnights bound 10 days
    for name in (f"{field}_mjo", f"{field}_kelvin", f"{field}_mjo_westward"):
        assert result[name].attrs["units"] == "m s-1"
    assert result["mjo_check_net_eastward"].attrs["units"] == "m2 s-2"


def test_wind_needs_field(olr_mod, wind_archive, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run_olr(olr_mod, wind_archive, _wind_forecast(tmp_path), tmp_path / "w.zarr")
    assert exc.value.code == 2


def test_wind_daily_mean_flag(olr_mod, wind_archive, tmp_path):
    result = _run_olr(
        olr_mod,
        wind_archive,
        _wind_forecast(tmp_path),
        tmp_path / "w.zarr",
        "--field",
        "u850",
        "--waves",
        "kelvin",
        "--wind-daily-mean",
    )
    assert int(result.is_forecast.sum()) == 11  # each step taken as a whole day


def test_instant_weights(olr_mod):
    init = pd.Timestamp("2026-03-01")
    days, w = olr_mod._instant_weights(init, pd.to_timedelta(np.arange(3), unit="D"))
    assert len(days) == 2
    np.testing.assert_allclose(w, [[0.5, 0.5, 0], [0, 0.5, 0.5]])
    days, w = olr_mod._instant_weights(init, pd.to_timedelta(np.arange(9) * 6, unit="h"))
    np.testing.assert_allclose(w[0, :5], [1 / 8, 1 / 4, 1 / 4, 1 / 4, 1 / 8])
    np.testing.assert_allclose(w.sum(axis=1), 1.0)


@pytest.mark.parametrize(("dropped", "ok"), [(2023, True), (2025, False)])
def test_wind_archive_gap(olr_mod, wind_archive, tmp_path, dropped, ok):
    """Years outside --clim-years and the lead-in may be missing; inside the lead-in exits 1."""
    import shutil

    folder = tmp_path / "gappy"
    folder.mkdir()
    for f in wind_archive.glob("era5_wind_30S30N_*.nc"):
        if f"_{dropped}." not in f.name:
            shutil.copy(f, folder)
    args = ("--field", "u850", "--waves", "kelvin", "--clim-years", "2019-2022")
    if ok:
        result = _run_olr(olr_mod, folder, _wind_forecast(tmp_path), tmp_path / "w.zarr", *args)
        assert "u850_kelvin" in result
    else:
        with pytest.raises(SystemExit) as exc:
            _run_olr(olr_mod, folder, _wind_forecast(tmp_path), tmp_path / "w.zarr", *args)
        assert exc.value.code == 1


def test_mjo_tight_wave(mod, tmp_path):
    result = _run(mod, tmp_path, _forecast(tmp_path), tmp_path / "t.zarr", "--waves", "mjo_tight")
    tight = result["precip_mjo_tight"]
    assert tight.dims == ("number", "time", "latitude", "longitude")
    assert tight.attrs["zonal_wavenumber"] == "(1, 5)"
    assert result["precip_mjo_tight_clim_amp_p90"].dims == ("phase", "longitude")
    # the filter is linear: the 5S-5N mean of the full field is the check's 5S-5N field
    band = tight.isel(latitude=(abs(tight.latitude) <= 5.0).values)
    mean = band.weighted(np.cos(np.deg2rad(band.latitude))).mean("latitude")
    np.testing.assert_allclose(mean.values, result["precip_mjo_tight_5s5n"].values, atol=1e-4)
    assert "tight band" in result["mjo_check_net_eastward"].attrs["long_name"]
    assert result["mjo_check_net_eastward_daily_5s5n"].dims == ("number", "time", "longitude")


def test_mjo_tight_alone_has_no_check(mod, tmp_path):
    inp = _forecast(tmp_path)
    out = tmp_path / "t.zarr"
    run_skill(
        mod.tropical_wave_filter,
        "-i", str(inp), "--obs-source", "dynamical", "--obs-cache", str(tmp_path / "cache"),
        "--clim-years", "2020-2025", "--leadin-days", "400", "--window-before", "10",
        "--waves", "mjo_tight", "--tight-band", "1-3/40-90", "-o", str(out),
    )  # fmt: skip
    result = xr.open_zarr(out, consolidated=True)
    assert "precip_mjo_tight" in result
    assert result["precip_mjo_tight"].attrs["period_days"] == "(40.0, 90.0)"
    assert not any(v.startswith("mjo_check") for v in result.data_vars)


@pytest.mark.parametrize(("refusals", "ok"), [(3, True), (99, False)])
def test_cache_move_waits_for_open_file(mod, tmp_path, monkeypatch, refusals, ok):
    """Windows refuses to replace a cache file another run has open: the move is retried."""
    import pathlib
    import time

    target, tmp = tmp_path / "era5_olr_2026.nc", tmp_path / f"era5_olr_2026.nc.{1234}.tmp"
    target.write_bytes(b"old")
    tmp.write_bytes(b"new")
    replace, tries = pathlib.Path.replace, []

    def busy_replace(self, dest):
        tries.append(dest)
        if len(tries) <= refusals:
            raise PermissionError(13, "Access is denied")
        return replace(self, dest)

    monkeypatch.setattr(pathlib.Path, "replace", busy_replace)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    if ok:
        mod._move_into_cache(tmp, target)
        assert target.read_bytes() == b"new" and len(tries) == refusals + 1
    else:
        with pytest.raises(mod.DataError, match="keeps it open"):
            mod._move_into_cache(tmp, target)
        assert target.read_bytes() == b"old" and not tmp.exists()
