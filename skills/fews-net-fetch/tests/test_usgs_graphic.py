"""--usgs-graphic: catalog families, period parsing, newest-before selection (listing mocked)."""

from __future__ import annotations

import datetime as dt
import io
import re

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
    seen = []

    def fake_get(url, *, missing_ok=False):
        seen.append(url)
        if url.endswith("/"):
            names = listings.get(url)
            return (
                None if names is None else "".join(f'<a href="{n}">{n}</a>' for n in names).encode()
            )
        return TINY_PNG

    monkeypatch.setattr(mod, "_get", fake_get)
    return seen


def _period(mod, family, name):
    fam = mod.load_catalog()["families"][family]
    return mod.graphic_period(re.fullmatch(fam["file"], name))


def test_period_codes(mod):
    assert _period(mod, "chirps-seasonal", "sa_chirps_seasaccum_anom_octmay_202669_lta.png") == (
        dt.date(2026, 12, 11),
        dt.date(2026, 12, 15),
    )
    assert _period(mod, "soil-moisture", "sa_monthly_fldas_soilmoi00_10cm_tavg_anom_2611.png")[
        1
    ] == dt.date(2026, 11, 30)
    assert _period(mod, "soil-moisture", "sa_monthly_fldas_soilmoi00_10cm_tavg_anom_9912.png")[
        0
    ] == dt.date(1999, 12, 1)
    assert _period(mod, "wrsi", "orsa202634dd.png") == (dt.date(2026, 12, 1), dt.date(2026, 12, 10))
    assert _period(mod, "rfe-dekadal", "salt26113rf.png") == (
        dt.date(2026, 11, 21),
        dt.date(2026, 11, 30),
    )
    assert _period(mod, "ndvi-pentadal", "sa2670stmean.png")[1] == dt.date(2026, 12, 20)
    # a season across New Year: Feb 2027 is in the second year
    assert _period(mod, "eta-seasonal", "d20262027101022_viirsSSEBopETv61_pct_anomaly.png")[
        0
    ] == dt.date(2027, 2, 11)


def test_seasonal_accumulation_newest_before_date(mod, monkeypatch, tmp_path):
    folder = f"{mod.load_catalog()['base']}africa/southern/pentadal/chirps/seasaccum/octmay/anom/lta/graphics/"
    names = [f"sa_chirps_seasaccum_anom_octmay_2026{p}_lta.png" for p in (64, 65, 69)]
    seen = _serve(
        mod, monkeypatch, {folder: names + ["sa_chirps_seasaccum_anom_octmay_202569_lta.png"]}
    )
    run_skill(
        mod.fetch,
        "--usgs-graphic",
        "chirps-seasonal",
        "--geo",
        "southern",
        "--opt",
        "stat=anomaly",
        "--end-time",
        "2026-11-28",
        "-o",
        str(tmp_path / "s.png"),
    )
    assert seen[-1] == folder + names[1]


def test_soil_moisture_skips_climatology_files(mod, monkeypatch, tmp_path):
    folder = f"{mod.load_catalog()['base']}africa/east/monthly/soilmoisture/sm_0_100cm/sm_pct_anomaly/graphics/"
    seen = _serve(
        mod,
        monkeypatch,
        {
            folder: [
                "ea_monthly_fldas_soilmoi00_100cm_wavg_pctanom_0012.png",
                "ea_monthly_fldas_soilmoi00_100cm_wavg_pctanom_2610.png",
            ]
        },
    )
    run_skill(
        mod.fetch,
        "--usgs-graphic",
        "soil-moisture",
        "--geo",
        "east",
        "--opt",
        "depth=0_100cm",
        "--opt",
        "stat=pct_anomaly",
        "-o",
        str(tmp_path / "m.png"),
    )
    assert seen[-1].endswith("_2610.png")


def test_missing_option_lists_values(mod, tmp_path, capsys):
    with pytest.raises(SystemExit):
        run_skill(
            mod.fetch,
            "--usgs-graphic",
            "chirps-seasonal",
            "--geo",
            "east",
            "--opt",
            "stat=total",
            "-o",
            str(tmp_path / "x.png"),
        )
    assert "octdec" in capsys.readouterr().err
