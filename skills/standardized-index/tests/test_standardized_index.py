"""Tests for standardized-index (synthetic monthly data; no network)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, run_skill, write_zarr
from scipy.stats import norm


@pytest.fixture(scope="module")
def mod():
    return load_skill("standardized-index", "standardize")


def _monthly(values, start="1991-01", lat=2, lon=3):
    times = pd.date_range(f"{start}-01", periods=len(values), freq="MS")
    data = np.broadcast_to(np.asarray(values, float)[:, None, None], (len(values), lat, lon))
    ds = xr.Dataset(
        {"precip": (("time", "latitude", "longitude"), data.copy())},
        coords={
            "time": times,
            "latitude": np.arange(lat, dtype=float),
            "longitude": np.arange(lon, dtype=float),
        },
    )
    ds["precip"].attrs["units"] = "mm day-1"
    return ds


def _run(mod, tmp_path, ds, *argv):
    path = tmp_path / "in.zarr"
    write_zarr(ds, path)
    out = tmp_path / "out.zarr"
    run_skill(mod.standardized_index, "-i", str(path), "-o", str(out), *argv)
    return xr.open_zarr(out)


def test_gringorten_ranks_and_ties(mod):
    values = np.array([[1.0], [2.0], [2.0], [4.0]])
    z, n = mod.gringorten_index(values, np.array([True] * 4))
    p = (np.array([1, 2.5, 2.5, 4]) - 0.44) / (4 + 0.12)
    np.testing.assert_allclose(z[:, 0], norm.ppf(p), rtol=1e-6)
    assert n[0] == 4


def test_value_outside_the_reference_is_ranked_as_added(mod):
    values = np.array([[1.0], [2.0], [3.0], [10.0]])
    z, _n = mod.gringorten_index(values, np.array([True, True, True, False]))
    # 10 is the largest of 4 values once added: rank 4 of n = 4.
    assert z[3, 0] == pytest.approx(norm.ppf((4 - 0.44) / 4.12), rel=1e-6)
    assert z[0, 0] == pytest.approx(norm.ppf((1 - 0.44) / 3.12), rel=1e-6)


def test_each_calendar_month_is_ranked_separately(mod, tmp_path):
    # 30 years; every month has values rising with the year, at a different level per month.
    years = 30
    values = [m * 100 + y for y in range(years) for m in range(12)]
    ds = _run(mod, tmp_path, _monthly(values), "--min-years", "20")
    spi = ds.precip_spi.isel(latitude=0, longitude=0)
    jan = spi.sel(time=spi.time.dt.month == 1).values
    np.testing.assert_allclose(jan, norm.ppf((np.arange(1, 31) - 0.44) / 30.12), rtol=1e-5)
    assert ds.precip_spi.attrs["units"] == "1"
    assert str(ds.time_bounds.values[0][1])[:10] == "1991-02-01"


def test_window_accumulates_and_drops_the_first_months(mod, tmp_path):
    values = np.arange(36 * 12, dtype=float)
    ds = _run(mod, tmp_path, _monthly(values), "--window", "3", "--min-years", "20")
    assert str(ds.time.values[0])[:10] == "1991-03-01"
    assert str(ds.time_bounds.values[0][0])[:10] == "1991-01-01"
    assert ds.precip_spi.attrs["accumulation_months"] == 3


def test_reference_period_and_min_years(mod, tmp_path):
    rng = np.random.default_rng(0)
    values = rng.gamma(2.0, 2.0, size=40 * 12)
    ds = _run(mod, tmp_path, _monthly(values), "--reference", "1991-2020", "--min-years", "25")
    assert np.isfinite(ds.precip_spi.values).all()
    ds = _run(mod, tmp_path, _monthly(values), "--reference", "1991-2010", "--min-years", "25")
    assert np.isnan(ds.precip_spi.values).all()


def test_missing_month_is_nan_and_breaks_the_window(mod, tmp_path):
    values = np.arange(30 * 12, dtype=float)
    ds_in = _monthly(values)
    ds_in = ds_in.drop_sel(time=np.datetime64("2000-06-01"))
    ds = _run(mod, tmp_path, ds_in, "--window", "2", "--min-years", "20")
    v = ds.precip_spi.isel(latitude=0, longitude=0)
    assert np.isnan(v.sel(time="2000-07-01").item())
    assert "2000-06-01" not in [str(t)[:10] for t in ds.time.values]


def test_daily_input_is_refused(mod, tmp_path):
    times = pd.date_range("2000-01-01", periods=60, freq="D")
    ds = xr.Dataset({"precip": ("time", np.ones(60))}, coords={"time": times})
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, ds)
    assert exc.value.code == 2


def test_gamma_fit_matches_scipy_mle(mod):
    from scipy.stats import gamma

    rng = np.random.default_rng(3)
    ref = rng.gamma(2.3, 40.0, size=(30, 4))
    alpha, beta, q, n = mod.gamma_fit(ref)
    for j in range(4):
        a, _loc, b = gamma.fit(ref[:, j], floc=0)
        assert alpha[j] == pytest.approx(a, rel=1e-4)
        assert beta[j] == pytest.approx(b, rel=1e-4)
    assert np.all(q == 0) and np.all(n == 30)


def test_gamma_index_mixes_in_zeros(mod):
    rng = np.random.default_rng(4)
    values = rng.gamma(1.5, 10.0, size=(40, 1))
    values[:10] = 0.0  # a quarter of the years are dry
    z, _n = mod.gamma_index(values, np.ones(40, bool))
    # A zero sits at H(0) = q = 0.25.
    assert z[0, 0] == pytest.approx(norm.ppf(0.25), abs=1e-5)
    assert np.all(z[10:, 0] > norm.ppf(0.25))


def test_gamma_refuses_negative_values(mod, tmp_path):
    from weather_skills_core import UsageError

    with pytest.raises(UsageError, match="empirical"):
        mod.gamma_index(np.array([[1.0], [-2.0], [3.0], [4.0]]), np.ones(4, bool))


def test_gamma_option_end_to_end(mod, tmp_path):
    rng = np.random.default_rng(5)
    values = rng.gamma(2.0, 30.0, size=30 * 12)
    out = _run(mod, tmp_path, _monthly(values), "--distribution", "gamma")
    spi = out["precip_spi"]
    assert spi.attrs["distribution"] == "gamma"
    assert "gamma" in out.attrs["standardized_index_method"]
    # A gamma SPI is not bounded by the sample size like the empirical one.
    assert float(abs(spi).max()) > 1.5
    assert abs(float(spi.mean())) < 0.2


def _glo_quantile(f, xi, alpha, k):
    return xi + alpha * (1 - ((1 - f) / f) ** k) / k


def test_l_moments_match_the_unbiased_estimator(mod):
    x = np.array([3.0, 1.0, 10.0, 4.0, 2.0, np.nan])
    l1, l2, t3, n = mod.l_moments(x)
    s = np.sort(x[np.isfinite(x)])
    m = len(s)
    j = np.arange(m)
    b0 = s.mean()
    b1 = np.sum(j / (m - 1) * s) / m
    b2 = np.sum(j * (j - 1) / ((m - 1) * (m - 2)) * s) / m
    assert n == 5
    np.testing.assert_allclose(
        [l1, l2, t3], [b0, 2 * b1 - b0, (6 * b2 - 6 * b1 + b0) / (2 * b1 - b0)]
    )


def test_glo_fit_recovers_parameters_and_gives_normal_index(mod):
    rng = np.random.default_rng(1)
    f = rng.uniform(size=(4000, 2))
    params = [(-0.5, 1.2, 0.15), (2.0, 0.6, -0.2)]
    x = np.stack([_glo_quantile(f[:, c], *params[c]) for c in range(2)], axis=1)
    xi, alpha, k, _ = mod.glo_fit(x)
    for c, (xi0, a0, k0) in enumerate(params):
        assert abs(xi[c] - xi0) < 0.06 and abs(alpha[c] - a0) < 0.05 and abs(k[c] - k0) < 0.03
    z, _ = mod.loglogistic_index(x, np.ones(len(x), bool))
    np.testing.assert_allclose(z.mean(axis=0), 0, atol=0.05)
    np.testing.assert_allclose(z.std(axis=0), 1, atol=0.05)
    # The CDF inverts the quantile function.
    np.testing.assert_allclose(mod.glo_cdf(_glo_quantile(0.3, 1.0, 2.0, 0.1), 1.0, 2.0, 0.1), 0.3)


def test_spei_from_pet_in_the_same_zarr(mod, tmp_path):
    rng = np.random.default_rng(2)
    n = 12 * 40
    ds = _monthly(rng.gamma(2.0, 1.5, n), start="1981-01")
    ds["eto"] = (ds["precip"].dims, rng.uniform(3, 6, ds["precip"].shape))
    ds["eto"].attrs["units"] = "mm/day"
    out = _run(mod, tmp_path, ds, "-v", "precip", "--pet", "eto", "--window", "3")
    spei = out["precip_spei"]
    assert spei.attrs["distribution"] == "log-logistic"
    assert spei.attrs["standardized_variable"] == "precip - eto"
    assert "L-moments" in out.attrs["standardized_index_method"]
    # Same as standardizing P - ETo directly with the log-logistic fit.
    direct = ds[["precip"]].copy()
    direct["precip"] = (ds["precip"] - ds["eto"]).assign_attrs(units="mm day-1")
    ref = _run(mod, tmp_path / "d", direct, "--distribution", "log-logistic", "--window", "3")
    np.testing.assert_allclose(spei.values, ref["precip_spi"].values)
    assert float(spei.std()) == pytest.approx(1, abs=0.1)


def test_spei_with_separate_pet_zarr_and_mid_month_labels(mod, tmp_path):
    rng = np.random.default_rng(3)
    n = 12 * 30
    ds = _monthly(rng.gamma(2.0, 1.5, n), start="1991-01")
    pet = _monthly(rng.uniform(3, 6, n), start="1991-01").rename(precip="eto")
    pet = pet.assign_coords(time=pet["time"] + np.timedelta64(14, "D"))
    pet_path = write_zarr(pet, tmp_path / "pet.zarr")
    out = _run(mod, tmp_path, ds, "--pet", "eto", "--pet-input", str(pet_path))
    assert out["precip_spei"].sizes["time"] == n
    assert np.isfinite(out["precip_spei"].values).all()


def test_pet_input_without_pet_and_gamma_on_balance_exit_2(mod, tmp_path):
    ds = _monthly(np.arange(1, 12 * 25 + 1, dtype=float))
    ds["eto"] = ds["precip"] * 0 + 400.0
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, ds, "--pet-input", str(write_zarr(ds, tmp_path / "p.zarr")))
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path / "g", ds, "-v", "precip", "--pet", "eto", "--distribution", "gamma")
    assert exc.value.code == 2
