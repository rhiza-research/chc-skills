"""--graphic: USGS published map PNGs (listing and PNG mocked)."""

from __future__ import annotations

import datetime as dt
import io

import pytest
from conftest import load_skill, run_skill
from PIL import Image


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buf, format="PNG")
    return buf.getvalue()


TINY_PNG = _png()


@pytest.fixture
def mod():
    return load_skill("fews-net-fetch", "fetch")


def _serve(mod, monkeypatch, listings):
    def fake_get(url, *, missing_ok=False):
        if url.endswith("/"):
            names = listings.get(url)
            if names is None:
                return None
            return "".join(f'<a href="{n}">{n}</a>' for n in names).encode()
        return TINY_PNG

    monkeypatch.setattr(mod, "_get", fake_get)


def test_pentadal_ndvi_period(mod, monkeypatch, tmp_path):
    folder = f"{mod.BASE}/east/pentadal/eviirs/ndvi/meananomaly/graphics/"
    _serve(mod, monkeypatch, {folder: ["ea2666stmean.png", "ea2667stmean.png", "ea2667stmean.pdf"]})
    out = run_skill(
        mod.fetch,
        "--graphic",
        "--pentadal",
        "-v",
        "ndvi_anomaly",
        "--region",
        "east",
        "--end-time",
        "2026-12-05",
        "-o",
        str(tmp_path / "n.png"),
    )
    assert out is None or (tmp_path / "n.png").read_bytes()[:8] == TINY_PNG[:8]


def test_wrsi_latest_picks_newest_dekad(mod, monkeypatch):
    folder = mod._graphics_folder("wrsi", "east", "et", "wrsi_anomaly", False)
    assert folder.endswith("/eastt/er/graphics/")
    pat = mod._graphic_pattern("wrsi", "east", "et", "wrsi_anomaly", None, False)
    names = ["wset202633er.png", "wset202634er.png", "oret202634dd.png"]
    hits = sorted((n for n in names if pat.fullmatch(n)), key=lambda n: pat.fullmatch(n).groups())
    assert hits[-1] == "wset202634er.png"


def test_dekad_stamp(mod):
    pat = mod._graphic_pattern(
        "ndvi", "southern", "sa", "ndvi_pct_of_mean", dt.date(2026, 10, 10), False
    )
    assert pat.fullmatch("sa202628pct.png")


def test_graphic_needs_png_output(mod):
    with pytest.raises(SystemExit):
        run_skill(mod.fetch, "--graphic", "-v", "wrsi", "--region", "southern", "-o", "x.zarr")


def test_missing_graphic_fails_loudly(mod, monkeypatch, tmp_path):
    folder = mod._graphics_folder("wrsi", "southern", "sa", "wrsi", False)
    _serve(mod, monkeypatch, {folder: ["wssa202634do.png"]})
    with pytest.raises(SystemExit):
        run_skill(
            mod.fetch,
            "--graphic",
            "-v",
            "wrsi",
            "--region",
            "southern",
            "--end-time",
            "2026-01-05",
            "-o",
            str(tmp_path / "w.png"),
        )
