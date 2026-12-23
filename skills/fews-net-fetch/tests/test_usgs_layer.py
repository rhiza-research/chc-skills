"""--usgs-layer: COG granule selection, rainfall naming and units (COG reads mocked)."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pytest
from conftest import load_skill


@pytest.fixture
def mod():
    return load_skill("fews-net-fetch", "fetch")


def _mock(mod, monkeypatch, layer, granules, units=""):
    monkeypatch.setattr(mod, "cog_granules", lambda name: granules)
    lats, lons = np.array([-1.0, 0.0]), np.array([30.0, 31.0])
    monkeypatch.setattr(
        mod, "read_cog_window", lambda url, bbox, factor: (np.full((2, 2), 5.0), lats, lons, units)
    )


def test_chirps_pentads_are_precip_in_mm(mod, monkeypatch):
    g = [
        ("chirps_20261001_20261005.tiff", dt.date(2026, 10, 1), dt.date(2026, 10, 5)),
        ("chirps_20261006_20261010.tiff", dt.date(2026, 10, 6), dt.date(2026, 10, 10)),
        ("chirps_20261011_20261015.tiff", dt.date(2026, 10, 11), dt.date(2026, 10, 15)),
    ]
    _mock(mod, monkeypatch, "chirps_global_pentad_anom", g)
    ds = mod.fetch_usgs_layer(
        "chirps_global_pentad_anom", dt.date(2026, 10, 1), dt.date(2026, 10, 10), None
    )
    assert list(ds.data_vars)[:1] == ["precip_anomaly"]
    assert ds["precip_anomaly"].attrs["units"] == "mm" and ds.sizes["time"] == 2


def test_unknown_units_fail(mod, monkeypatch):
    g = [("lst_20261001_20261010.tiff", dt.date(2026, 10, 1), dt.date(2026, 10, 10))]
    _mock(mod, monkeypatch, "eviirs-lst_global_dekad_anom", g)
    with pytest.raises(mod.DataError, match="no units"):
        mod.fetch_usgs_layer(
            "eviirs-lst_global_dekad_anom", dt.date(2026, 10, 1), dt.date(2026, 10, 10), None
        )
