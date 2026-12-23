"""region-facts: classes parsing, zonal statistics and --zones / --groups features (offline)."""

from __future__ import annotations

import json

import numpy as np
import pytest
from conftest import load_skill


@pytest.fixture(scope="module")
def mod():
    return load_skill("region-facts", "facts")


def _square(name, w, s, e, n, country=None):
    ring = [[w, s], [e, s], [e, n], [w, n], [w, s]]
    return {
        "type": "Feature",
        "properties": {"name": name, "country": country},
        "geometry": {"type": "Polygon", "coordinates": [ring]},
    }


def test_parse_classes(mod):
    assert mod.parse_classes("<75, >=110") == [("<75", "<", 75.0), (">=110", ">=", 110.0)]
    with pytest.raises(mod.UsageError):
        mod.parse_classes("75")


def test_zones_geojson_feeds_zonal(mod, tmp_path):
    gj = {
        "type": "FeatureCollection",
        "features": [_square("west", 0, 0, 1, 1), _square("east", 1, 0, 2, 1)],
    }
    path = tmp_path / "z.geojson"
    path.write_text(json.dumps(gj))
    feats = mod.zone_features(str(path), "name", None, None)
    assert [f["properties"]["level"] for f in feats] == ["zone", "zone"]
    lats = np.arange(0.05, 1.0, 0.1)
    lons = np.arange(0.05, 2.0, 0.1)
    values = np.where(lons[None, :] < 1, 10.0, 30.0) * np.ones((lats.size, 1))
    rows = mod.zonal(values, lats, lons, feats, mod.parse_classes(">20"), 1)
    by = {r["name"]: r for r in rows}
    assert by["west"]["mean"] == 10.0 and by["east"]["mean"] == 30.0
    assert by["east"]["area_pct"][">20"] == 100 and by["west"]["area_pct"][">20"] == 0


def test_zones_need_name_field(mod, tmp_path):
    path = tmp_path / "z.geojson"
    path.write_text(json.dumps(_square("a", 0, 0, 1, 1)))
    with pytest.raises(Exception, match="zone-field"):
        mod.zone_features(str(path), "label", None, None)


def test_groups_union_admin_units(mod, tmp_path, monkeypatch):
    from weather_skills_core import region

    pool = [
        _square("A", 0, 0, 1, 1, "Land"),
        _square("B", 1, 0, 2, 1, "Land"),
        _square("C", 2, 0, 3, 1, "Land"),
    ]
    land = _square("Land", 0, 0, 3, 1)
    land["properties"]["name"] = "Land"
    monkeypatch.setattr(
        region, "level_features", lambda level, bbox=None: [land] if level == "country" else pool
    )
    spec = tmp_path / "g.json"
    spec.write_text(
        json.dumps({"AB": {"country": "Land", "level": "admin_2", "units": ["A", "B"]}})
    )
    (feat,) = mod.zone_features(None, "name", str(spec), None)
    from shapely.geometry import shape

    assert shape(feat["geometry"]).area == pytest.approx(2.0)
    spec.write_text(json.dumps({"X": {"country": "Land", "level": "admin_2", "units": ["Z"]}}))
    with pytest.raises(Exception, match="known: A, B, C"):
        mod.zone_features(None, "name", str(spec), None)


def test_preliminary_from_is_carried(mod, tmp_path, monkeypatch):
    import pandas as pd
    import xarray as xr
    from conftest import run_skill
    from weather_skills_core import region

    land = _square("Land", 0, 0, 2, 1)
    land["properties"]["iso3"] = "LND"
    monkeypatch.setattr(
        region, "level_features", lambda level, bbox=None: [land] if level == "country" else []
    )
    lats, lons = np.arange(0.05, 1.0, 0.1), np.arange(0.05, 2.0, 0.1)
    ds = xr.Dataset(
        {"sm": (("time", "latitude", "longitude"), np.full((2, lats.size, lons.size), 80.0))},
        coords={
            "time": pd.to_datetime(["2026-10-01", "2026-11-01"]),
            "latitude": lats,
            "longitude": lons,
        },
        attrs={"preliminary_from": "2026-11-01"},
    )
    ds["sm"].attrs["units"] = "%"
    ds.to_zarr(tmp_path / "sm.zarr")
    for idx, expect in ((1, "2026-11-01"), (0, None)):
        out = tmp_path / f"f{idx}.json"
        args = ["--zarr", str(tmp_path / "sm.zarr"), "--var", "sm", "--time-index", str(idx)]
        args += ["--countries", "LND", "--level", "country", "--name", "sm"]
        run_skill(mod.facts, *args, "--describe", "Soil moisture", "-o", str(out))
        got = json.loads(out.read_text(encoding="utf-8"))
        assert got.get("preliminary_from") == expect
        assert got["describe"].endswith("(preliminary data from 2026-11-01)") == bool(expect)
