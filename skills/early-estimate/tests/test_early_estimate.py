"""Tests for early-estimate (synthetic data; no network)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, run_skill, write_zarr

LATS = [0.025, 0.075]
LONS = [35.025, 35.075, 35.125]


@pytest.fixture(scope="module")
def mod():
    return load_skill("early-estimate", "early_estimate")


def _obs(start="1990-01-01", end="2026-12-05", seed=0):
    days = pd.date_range(start, end, freq="D")
    rng = np.random.default_rng(seed)
    rain = rng.gamma(0.6, 6.0, size=(len(days), len(LATS), len(LONS)))
    rain[rng.random(rain.shape) < 0.4] = 0.0
    ds = xr.Dataset(
        {"precip": (("time", "latitude", "longitude"), rain.astype("float32"))},
        coords={"time": days, "latitude": LATS, "longitude": LONS},
    )
    ds["precip"].attrs.update(units="mm day-1")
    ds.attrs.update(data_interval="1 day", weather_skills_source="chirps")
    return ds


def _forecast(init, n, fill, interval="1 day", members=None, units="mm day-1"):
    step_days = pd.Timedelta(interval).days
    steps = np.array([np.timedelta64(k * step_days, "D") for k in range(n)]).astype(
        "timedelta64[ns]"
    )
    dims = ["step", "latitude", "longitude"]
    shape = [n, len(LATS), len(LONS)]
    coords = {"time": np.datetime64(init, "ns"), "step": steps, "latitude": LATS, "longitude": LONS}
    if members:
        dims, shape = ["number", *dims], [members, *shape]
        coords["number"] = np.arange(members)
    data = np.broadcast_to(
        np.asarray(fill, "float32").reshape((-1,) + (1,) * 3) if members else np.float32(fill),
        shape,
    ).copy()
    ds = xr.Dataset({"precip": (dims, data)}, coords=coords)
    ds["precip"].attrs.update(units=units)
    ds.attrs.update(data_interval=interval, weather_skills_source="test-fc")
    return ds


def _run(mod, tmp_path, obs, *argv, forecasts=(), name="out"):
    args = []
    for k, ds in enumerate(obs if isinstance(obs, list) else [obs]):
        p = tmp_path / f"{name}_obs{k}.zarr"
        write_zarr(ds, p)
        args += ["--obs", str(p)]
    for k, ds in enumerate(forecasts):
        p = tmp_path / f"{name}_fc{k}.zarr"
        write_zarr(ds, p)
        args += ["--forecast", str(p)]
    out = tmp_path / f"{name}.zarr"
    run_skill(mod.early_estimate, *args, "-o", str(out), *argv)
    return xr.open_zarr(out).load()


def _window_totals(obs, start, end, years):
    tot = []
    for y in years:
        off = pd.DateOffset(years=y - pd.Timestamp(start).year)
        a, b = pd.Timestamp(start) + off, pd.Timestamp(end) + off
        tot.append(obs["precip"].sel(time=slice(a, b)).sum("time").values)
    return np.stack(tot)


# ---------------------------------------------------------------- calendar


@pytest.mark.parametrize(
    ("day", "unit", "start", "end"),
    [
        ("2026-12-05", "pentad", "2026-12-01", "2026-12-05"),
        ("2026-11-28", "pentad", "2026-11-26", "2026-11-30"),
        ("2026-01-31", "pentad", "2026-01-26", "2026-01-31"),
        ("2026-02-27", "dekad", "2026-02-21", "2026-02-28"),
        ("2026-03-15", "month", "2026-03-01", "2026-03-31"),
    ],
)
def test_chc_calendar_periods(mod, day, unit, start, end):
    assert mod.period_start(day, unit) == pd.Timestamp(start)
    assert mod.period_end(day, unit) == pd.Timestamp(end)


def test_window_from_length_counts_back_whole_pentads(mod):
    assert mod.window_from_length(pd.Timestamp("2026-12-05"), 6, "pentad") == pd.Timestamp(
        "2026-11-06"
    )
    assert mod.window_from_length(pd.Timestamp("2026-12-20"), 9, "pentad") == pd.Timestamp(
        "2026-11-06"
    )
    assert mod.last_complete_end(pd.Timestamp("2026-12-08"), "pentad") == pd.Timestamp("2026-12-05")
    assert mod.parse_length("3 dekads") == (3, "dekad")


# ---------------------------------------------------------------- products


def test_observed_window_matches_hand_computation(mod, tmp_path):
    from scipy.stats import gamma, norm

    obs = _obs()
    out = _run(mod, tmp_path, obs, "--length", "6 pentad", "--reference", "1996-2025")
    assert out.attrs["early_estimate_window"] == "2026-11-06 to 2026-12-05"
    hist_years = list(range(1990, 2026))
    hist = _window_totals(obs, "2026-11-06", "2026-12-05", hist_years)
    cur = obs["precip"].sel(time=slice("2026-11-06", "2026-12-05")).sum("time").values
    ref = hist[6:36]
    avg = ref.mean(axis=0)
    o = out.isel(time=0)
    np.testing.assert_allclose(o["precip_total"], cur, rtol=1e-5)
    np.testing.assert_allclose(o["precip_average"], avg, rtol=1e-5)
    np.testing.assert_allclose(o["precip_anomaly"], cur - avg, rtol=1e-4, atol=1e-3)
    np.testing.assert_allclose(
        o["precip_percent_of_average"], 100 * (cur + 6) / (avg + 6), rtol=1e-4
    )
    a, _loc, b = gamma.fit(ref[:, 0, 0], floc=0)
    assert float(o["precip_spi"][0, 0]) == pytest.approx(
        norm.ppf(gamma.cdf(cur[0, 0], a, scale=b)), abs=2e-3
    )
    assert float(o["precip_rank"][0, 0]) == 1 + np.sum(hist[:, 0, 0] < cur[0, 0])
    assert int(o["precip_rank_count"][0, 0]) == len(hist_years) + 1
    assert o["time_bounds"].values[1] == np.datetime64("2026-12-06")
    assert "precip_prob_below" not in out


def test_forecasts_continue_in_priority_order_and_weekly_rates_spread(mod, tmp_path):
    obs = _obs()
    short = _forecast("2026-12-06", 10, 2.0)  # 6-15 Dec at 2 mm/day
    weekly = _forecast("2026-12-01", 4, 5.0, interval="7 day")  # 1-28 Dec at 5 mm/day
    out = _run(
        mod,
        tmp_path,
        obs,
        "--start-time",
        "2026-11-06",
        "--end-time",
        "2026-12-25",
        forecasts=[short, weekly],
    ).isel(time=0)
    observed = obs["precip"].sel(time=slice("2026-11-06", "2026-12-05")).sum("time").values
    np.testing.assert_allclose(out["precip_observed_total"], observed, rtol=1e-5)
    # 10 days at 2 (short range) then 16-25 Dec (10 days) at 5 from the weekly forecast.
    np.testing.assert_allclose(out["precip_forecast_total"], 20 + 50, rtol=1e-5)
    np.testing.assert_allclose(out["precip_total"], observed + 70, rtol=1e-5)
    assert "forecast #2" in out.attrs["early_estimate_sources"]


def test_forecast_amounts_in_mm_become_rates(mod, tmp_path):
    fc = _forecast("2026-12-06", 1, 30.0, interval="15 day", units="mm")
    out = _run(mod, tmp_path, _obs(), "--length", "9 pentad", forecasts=[fc]).isel(time=0)
    assert out.attrs["early_estimate_window"] == "2026-11-06 to 2026-12-20"
    obs = _obs()["precip"].sel(time=slice("2026-11-06", "2026-12-05")).sum("time").values
    np.testing.assert_allclose(out["precip_total"], obs + 30, rtol=1e-5)
    assert float(out["precip_percent_of_average"].attrs["poa_offset_mm"]) == 9


def test_members_give_tercile_probabilities(mod, tmp_path):
    fc = _forecast("2026-12-06", 15, [0.0, 0.0, 50.0, 50.0], members=4)
    out = _run(mod, tmp_path, _obs(), "--length", "9 pentad", forecasts=[fc]).isel(time=0)
    assert out["precip_total"].dims == ("number", "latitude", "longitude")
    p = out["precip_prob_below"] + out["precip_prob_near"] + out["precip_prob_above"]
    np.testing.assert_allclose(p, 1.0, rtol=1e-6)
    # Two members are very wet (750 mm in 15 days): at least half the outcomes above normal.
    assert float(out["precip_prob_above"].min()) >= 0.5


def test_continuation_by_analog_years(mod, tmp_path):
    obs = _obs()
    out = _run(
        mod,
        tmp_path,
        obs,
        "--start-time",
        "2026-11-06",
        "--end-time",
        "2026-12-31",
        "--continuation",
        "years",
        "--continuation-years",
        "1997, 2015",
        "--continuation-years",
        "2023",
    ).isel(time=0)
    assert list(out["scenario"].values) == [1997, 2015, 2023]
    observed = obs["precip"].sel(time=slice("2026-11-06", "2026-12-05")).sum("time").values
    for y in (1997, 2015, 2023):
        rest = obs["precip"].sel(time=slice(f"{y}-12-06", f"{y}-12-31")).sum("time").values
        np.testing.assert_allclose(out["precip_total"].sel(scenario=y), observed + rest, rtol=1e-5)
    assert "precip_prob_above" in out
    assert "analog years 1997 2015 2023" in out.attrs["early_estimate_sources"]


def test_continuation_by_climatology(mod, tmp_path):
    obs = _obs()
    out = _run(
        mod,
        tmp_path,
        obs,
        "--start-time",
        "2026-11-06",
        "--end-time",
        "2026-12-31",
        "--continuation",
        "climatology",
    ).isel(time=0)
    observed = obs["precip"].sel(time=slice("2026-11-06", "2026-12-05")).sum("time").values
    rest = _window_totals(obs, "2026-12-06", "2026-12-31", range(1996, 2026)).mean(axis=0)
    np.testing.assert_allclose(out["precip_total"], observed + rest, rtol=1e-5)


def test_obs_can_be_split_over_several_zarrs(mod, tmp_path):
    obs = _obs()
    parts = [obs.sel(time=slice(f"{y}-11-01", f"{y}-12-31")) for y in range(1990, 2027)]
    one = _run(mod, tmp_path, obs, "--length", "6 pentad", name="one")
    many = _run(mod, tmp_path, parts, "--length", "6 pentad", name="many")
    for v in ("precip_total", "precip_average", "precip_spi", "precip_rank"):
        np.testing.assert_allclose(one[v], many[v], rtol=1e-5)


# ---------------------------------------------------------------- refusals


def _exit_code(mod, tmp_path, obs, *argv, forecasts=()):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, obs, *argv, forecasts=forecasts)
    return exc.value.code


def test_window_past_the_sources_needs_continuation(mod, tmp_path, capsys):
    code = _exit_code(
        mod, tmp_path, _obs(), "--start-time", "2026-11-06", "--end-time", "2026-12-20"
    )
    assert code == 2
    assert "--continuation" in capsys.readouterr().err


def test_gap_before_the_forecast_exits(mod, tmp_path, capsys):
    fc = _forecast("2026-12-08", 10, 1.0)
    assert _exit_code(mod, tmp_path, _obs(), "--length", "9 pentad", forecasts=[fc]) == 2
    assert "no source covers" in capsys.readouterr().err


def test_forecast_on_another_grid_exits(mod, tmp_path, capsys):
    fc = _forecast("2026-12-06", 15, 1.0).assign_coords(latitude=[0.0, 0.5])
    assert _exit_code(mod, tmp_path, _obs(), "--length", "9 pentad", forecasts=[fc]) == 2
    assert "--reference-grid" in capsys.readouterr().err


def test_end_must_close_a_pentad_with_length(mod, tmp_path, capsys):
    assert (
        _exit_code(mod, tmp_path, _obs(), "--length", "6 pentad", "--end-time", "2026-12-04") == 2
    )
    assert "not the last day" in capsys.readouterr().err


def test_too_few_reference_years_exits(mod, tmp_path, capsys):
    code = _exit_code(mod, tmp_path, _obs(start="2010-01-01"), "--length", "6 pentad")
    assert code == 2
    assert "reference" in capsys.readouterr().err
