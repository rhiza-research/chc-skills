"""Tests for rank (synthetic data; no network)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, run_skill, write_zarr


@pytest.fixture(scope="module")
def mod():
    return load_skill("rank", "rank")


def _yearly(values, start=1981):
    values = np.asarray(values, float)
    times = pd.date_range(f"{start}-11-06", periods=len(values), freq="12MS")
    ds = xr.Dataset(
        {
            "precip": (
                ("time", "latitude", "longitude"),
                np.broadcast_to(values[:, None, None], (len(values), 2, 2)).copy(),
            )
        },
        coords={"time": times, "latitude": [0.0, 1.0], "longitude": [30.0, 31.0]},
    )
    ds["precip"].attrs["units"] = "mm"
    return ds


def _run(mod, tmp_path, ds, *argv):
    path = tmp_path / "in.zarr"
    write_zarr(ds, path)
    out = tmp_path / "out.zarr"
    run_skill(mod.rank, "-i", str(path), "-o", str(out), *argv)
    return xr.open_zarr(out).load()


@pytest.mark.parametrize(
    ("ties", "expected"),
    [("average", [1, 2.5, 2.5, 4]), ("min", [1, 2, 2, 4]), ("max", [1, 3, 3, 4])],
)
def test_tie_rules(mod, ties, expected):
    r, n = mod.rank_values(np.array([[1.0], [2.0], [2.0], [5.0]]), np.ones(4, bool), ties)
    np.testing.assert_allclose(r[:, 0], expected)
    assert np.all(n == 4)


def test_entry_outside_reference_is_ranked_as_added(mod):
    values = np.array([[3.0], [1.0], [2.0], [0.5]])
    r, n = mod.rank_values(values, np.array([True, True, True, False]))
    assert r[3, 0] == 1 and n[3, 0] == 4
    assert r[0, 0] == 3 and n[0, 0] == 3


def test_end_to_end_with_reference_and_descending(mod, tmp_path):
    rng = np.random.default_rng(0)
    values = rng.permutation(np.arange(46.0))  # 1981-2026, all distinct
    out = _run(mod, tmp_path, _yearly(values), "--reference", "1996-2025")
    r = out["precip_rank"].isel(latitude=0, longitude=0).values
    ref = values[15:45]
    # 2026 is outside the reference: rank among the 30 reference years plus itself.
    assert r[-1] == 1 + np.sum(ref < values[-1])
    assert int(out["precip_rank_count"][-1, 0, 0]) == 31
    assert int(out["precip_rank_count"][20, 0, 0]) == 30
    assert out.attrs["rank_reference"] == "1996-2025"
    down = _run(mod, tmp_path, _yearly(values), "--descending")
    d = down["precip_rank"].isel(latitude=0, longitude=0).values
    np.testing.assert_allclose(d, 47 - (np.argsort(np.argsort(values)) + 1))


def test_nan_and_min_count(mod, tmp_path):
    values = np.arange(12.0)
    ds = _yearly(values)
    ds["precip"][:, 0, 0] = np.nan
    ds["precip"][:5, 1, 1] = np.nan  # 7 values left in that cell
    out = _run(mod, tmp_path, ds)
    assert out["precip_rank"][:, 0, 0].isnull().all()
    assert out["precip_rank"][:, 1, 1].isnull().all()  # fewer than 10
    assert float(out["precip_rank"][-1, 0, 1]) == 12


def test_unknown_dim_exits(mod, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, _yearly(np.arange(12.0)), "--dim", "number")
    assert exc.value.code == 2
