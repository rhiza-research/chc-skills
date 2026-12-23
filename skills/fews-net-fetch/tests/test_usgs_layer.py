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


def _pentads(prefix, days):
    return [
        (f"{prefix}_{d:%Y%m%d}_{d + dt.timedelta(days=4):%Y%m%d}.tiff", d, d + dt.timedelta(days=4))
        for d in days
    ]


NOV = [dt.date(2026, 11, d) for d in (16, 21, 26)]
DEC = [dt.date(2026, 12, d) for d in (1, 6, 11)]


def test_partial_window_fails(mod, monkeypatch):
    _mock(mod, monkeypatch, "chirps-prelim_global_pentad_anom", _pentads("p", DEC))
    with pytest.raises(
        mod.DataError, match="only part of the window.*chirps-latest_global_pentad_anom joins"
    ):
        mod.fetch_usgs_layer(
            "chirps-prelim_global_pentad_anom", dt.date(2026, 11, 16), dt.date(2026, 12, 15), None
        )


def test_partial_window_at_end_fails(mod, monkeypatch):
    _mock(mod, monkeypatch, "chirps_global_pentad_anom", _pentads("c", NOV))
    with pytest.raises(mod.DataError, match="would end on 2026-11-30"):
        mod.fetch_usgs_layer(
            "chirps_global_pentad_anom", dt.date(2026, 11, 16), dt.date(2026, 12, 15), None
        )


def test_latest_joins_final_and_preliminary(mod, monkeypatch):
    by_layer = {
        "chirps_global_pentad_anom": _pentads("c", NOV),
        # the preliminary layer repeats the last final pentad; that one stays final
        "chirps-prelim_global_pentad_anom": _pentads("p", [NOV[-1], *DEC]),
    }
    _mock(mod, monkeypatch, "x", [])
    monkeypatch.setattr(mod, "cog_granules", lambda name: by_layer[name])
    urls = []
    lats, lons = np.array([-1.0, 0.0]), np.array([30.0, 31.0])

    def read(url, bbox, factor):
        urls.append(url)
        return np.full((2, 2), 5.0), lats, lons, ""

    monkeypatch.setattr(mod, "read_cog_window", read)
    ds = mod.fetch_usgs_layer(
        "chirps-latest_global_pentad_anom", dt.date(2026, 11, 16), dt.date(2026, 12, 15), None
    )
    assert ds.sizes["time"] == 6 and "precip_anomaly" in ds
    assert ds.attrs["preliminary_from"] == "2026-12-01"
    assert (
        sum("/chirps-prelim_" in u for u in urls) == 3 and sum("/chirps_" in u for u in urls) == 3
    )


def _months(prefix, months):
    return [
        (
            f"{prefix}_2026{m:02d}01_2026{m:02d}{last:02d}.tiff",
            dt.date(2026, m, 1),
            dt.date(2026, m, last),
        )
        for m, last in months
    ]


def test_soil_moisture_latest_reads_preliminary_month(mod, monkeypatch):
    by_layer = {
        "soilmoisture-0-100cm_global_month_pctm": _months("pctm", [(9, 30), (10, 31)]),
        # the preliminary folder keeps a stray old month; only months after the final layer count
        "soilmoisture-0-100cm-prelim_global_month_pctm": [
            ("pctm_20250701_20250731.tiff", dt.date(2025, 7, 1), dt.date(2025, 7, 31)),
            *_months("pctm", [(11, 30)]),
        ],
    }
    _mock(mod, monkeypatch, "x", [])
    monkeypatch.setattr(mod, "cog_granules", lambda name: by_layer[name])
    ds = mod.fetch_usgs_layer(
        "soilmoisture-0-100cm-latest_global_month_pctm",
        dt.date(2026, 11, 1),
        dt.date(2026, 11, 30),
        None,
    )
    assert list(ds.data_vars) == ["soilmoisture_0_100cm_pctm"]
    assert ds["soilmoisture_0_100cm_pctm"].attrs["units"] == "%"
    assert ds.attrs["preliminary_from"] == "2026-11-01"
    assert ds.attrs["comment"].startswith("No final soilmoisture-0-100cm; preliminary")
    # once the final month is out, the same name reads it as final
    by_layer["soilmoisture-0-100cm_global_month_pctm"] += _months("pctm", [(11, 30)])
    ds = mod.fetch_usgs_layer(
        "soilmoisture-0-100cm-latest_global_month_pctm",
        dt.date(2026, 11, 1),
        dt.date(2026, 11, 30),
        None,
    )
    assert ds.attrs["preliminary_from"] == "none"


def test_final_layer_short_at_end_points_to_preliminary(mod, monkeypatch):
    _mock(
        mod,
        monkeypatch,
        "soilmoisture-0-100cm_global_month_pctm",
        _months("pctm", [(10, 31)]),
    )
    with pytest.raises(mod.DataError, match="soilmoisture-0-100cm-latest_global_month_pctm"):
        mod.fetch_usgs_layer(
            "soilmoisture-0-100cm_global_month_pctm",
            dt.date(2026, 11, 1),
            dt.date(2026, 11, 30),
            None,
        )
