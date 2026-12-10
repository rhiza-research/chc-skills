"""Tests for analog-composite (synthetic yearly fields; no network)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, run_skill, write_zarr


@pytest.fixture(scope="module")
def mod():
    return load_skill("analog-composite", "composite")


ANALOGS = [1982, 1987, 1991, 1997, 2002, 2009, 2015]


def _yearly(first=1981, last=2020, month=2, dry=0.5, trend=0.0, seed=0, cells=(3, 4)):
    """Seasonal rainfall per year; analog years (+1 for the DJF offset) are dry in cell row 0."""
    rng = np.random.default_rng(seed)
    years = np.arange(first, last + 1)
    vals = rng.gamma(9.0, 1.0 / 3.0, size=(len(years), *cells)) + 2.0
    vals += trend * (years - years.mean())[:, None, None]
    for k, y in enumerate(years):
        if y - 1 in ANALOGS:
            vals[k, 0] *= dry
    times = pd.to_datetime([f"{y}-{month:02d}-01" for y in years])
    ds = xr.Dataset(
        {"precip": (("time", "latitude", "longitude"), vals)},
        coords={
            "time": times,
            "latitude": np.arange(cells[0], dtype=float),
            "longitude": np.arange(cells[1], dtype=float),
        },
    )
    ds["precip"].attrs["units"] = "mm day-1"
    return ds


def _run(mod, tmp_path, ds, *argv):
    n = len(list(tmp_path.glob("out*.zarr")))
    path = tmp_path / f"in{n}.zarr"
    write_zarr(ds, path)
    out = tmp_path / f"out{n}.zarr"
    run_skill(mod.analog_composite, "-i", str(path), "-o", str(out), *argv)
    return xr.open_zarr(out)


def test_parse_years(mod):
    assert mod.parse_years(["1982 1997,2015", "2001-2003"]) == [1982, 1997, 2001, 2002, 2003, 2015]
    with pytest.raises(mod.UsageError):
        mod.parse_years("97")


def test_dry_analogs_give_a_low_composite(mod, tmp_path):
    years = " ".join(map(str, ANALOGS))
    ds = _run(
        mod, tmp_path, _yearly(), "--years", years, "--year-offset", "1", "--reference", "1991-2020"
    )
    dry = ds.isel(latitude=0)
    wet = ds.isel(latitude=2)
    assert (dry.precip_percent_of_average < 75).all()
    assert (dry.precip_frequency_lower_tercile >= 0.7).all()
    assert (dry.precip_dominant_tercile == -1).all()
    assert (dry.precip_p_wilcoxon < 0.01).all() and (dry.precip_p_bootstrap < 0.05).all()
    assert (wet.precip_p_wilcoxon > 0.01).mean() > 0.5
    assert ds.precip_anomaly.attrs["units"] == "mm day-1"
    assert ds.precip_percent_of_average.attrs["units"] == "%"
    assert ds.attrs["analog_years"] == "1983 1988 1992 1998 2003 2010 2016"
    assert ds.attrs["reference_period"] == "1991-2020"
    assert int(ds.precip_analog_count.max()) == 7


def test_trend_alone_is_not_robust_after_detrending(mod, tmp_path):
    # No analog signal (dry=1), but a strong trend and late analog years.
    late = "2012 2014 2016 2017 2018 2019"
    ds_in = _yearly(dry=1.0, trend=0.3)
    raw = _run(mod, tmp_path, ds_in, "--years", late, "--no-detrend")
    det = _run(mod, tmp_path, ds_in, "--years", late)
    assert float(raw.precip_p_bootstrap.mean()) < 0.05
    assert float(det.precip_p_bootstrap.mean()) > 0.1


def test_month_selects_one_step_per_year(mod, tmp_path):
    a = _yearly(month=2)
    b = _yearly(month=5, seed=1)
    ds_in = xr.concat([a, b], dim="time").sortby("time")
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, ds_in, "--years", "1982 1997")
    assert exc.value.code == 2
    ds = _run(mod, tmp_path, ds_in, "--years", "1983 1998", "--month", "2", "--bootstrap", "0")
    assert "precip_p_bootstrap" not in ds and ds.attrs["composite_month"] == 2


def test_absent_analog_year_is_a_usage_error(mod, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, _yearly(), "--years", "1975 1982")
    assert exc.value.code == 2


def test_temperature_anomaly_units(mod, tmp_path):
    ds_in = _yearly().rename(precip="tmax")
    ds_in["tmax"].attrs["units"] = "degree_Celsius"
    ds = _run(mod, tmp_path, ds_in, "--years", "1983 1998 2016", "--bootstrap", "0")
    assert ds.tmax_anomaly.attrs["units"] == "delta_degC"
