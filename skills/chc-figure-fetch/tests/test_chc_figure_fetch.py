"""chc-figure-fetch: URL resolution, archive lookup, --max-age (HTTP mocked)."""

from __future__ import annotations

import datetime as dt
import email.utils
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
    return load_skill("chc-figure-fetch", "fetch")


def _listing(names):
    rows = "".join(
        f'<tr><td class="link"><a href="{n}" title="{n}">{n}</a></td><td class="size">1 MiB</td>'
        f'<td class="date">2026-Dec-17 02:26</td></tr>'
        for n in names
    )
    return f"<table>{rows}</table>".encode()


def _serve(mod, monkeypatch, listings, age_days=1):
    seen = []

    def fake_request(url, *, method="GET", missing_ok=False):
        seen.append(url)
        if url.endswith("/"):
            return (_listing(listings[url]), {}) if url in listings else None
        when = dt.datetime.now(dt.UTC) - dt.timedelta(days=age_days)
        return TINY_PNG, {"Last-Modified": email.utils.format_datetime(when, usegmt=True)}

    monkeypatch.setattr(mod, "_request", fake_request)
    return seen


def test_pentad_math(mod):
    assert mod.pentad_of(dt.date(2026, 12, 5)) == 67
    assert mod.pentad_of(dt.date(2026, 12, 31)) == 72
    assert mod.pentad_bounds(2026, 72) == (dt.date(2026, 12, 26), dt.date(2026, 12, 31))
    assert mod.season_start("oct_to_apr", dt.date(2027, 1, 5)) == dt.date(2026, 10, 1)


def test_dated_early_estimate_uses_archive(mod, monkeypatch, tmp_path):
    folder = f"{mod.BASE}/Early_Estimates/v3/Seasonal_Rainfall/observed/africa_east/oct_to_dec/pngs/archive/"
    seen = _serve(
        mod,
        monkeypatch,
        {folder: ["Anomaly_13PentAccum_2025_p67.png", "Anomaly_13PentAccum_2026_p67.png"]},
    )
    run_skill(
        mod.fetch,
        "--product",
        "early-estimate",
        "--region",
        "africa_east",
        "--season",
        "oct_to_dec",
        "--stat",
        "Anomaly",
        "--date",
        "2026-12-03",
        "-o",
        str(tmp_path / "a.png"),
    )
    assert seen[-1] == folder + "Anomaly_13PentAccum_2026_p67.png"


def test_chirps_gefs_unarchived_date_fails(mod, monkeypatch, tmp_path):
    folder = f"{mod.BASE}/CHIRPS-GEFS/v3/15_day/latest_pngs/archive/"
    _serve(mod, monkeypatch, {folder: ["c3g_total_africa_east_2026.08.01.png"]})
    with pytest.raises(SystemExit):
        run_skill(
            mod.fetch,
            "--product",
            "chirps-gefs",
            "--region",
            "africa_east",
            "--date",
            "2026-12-14",
            "-o",
            str(tmp_path / "c.png"),
        )


def test_max_age_rejects_stale_latest(mod, monkeypatch, tmp_path):
    _serve(mod, monkeypatch, {}, age_days=105)
    with pytest.raises(SystemExit):
        run_skill(
            mod.fetch,
            "--product",
            "nmme",
            "--region",
            "E_Africa",
            "--max-age",
            "45",
            "-o",
            str(tmp_path / "n.png"),
        )


def test_wrsi_has_no_dated_archive(mod, tmp_path):
    with pytest.raises(SystemExit):
        run_skill(
            mod.fetch,
            "--product",
            "wrsi",
            "--region",
            "East_Africa",
            "--season",
            "OctFeb_ShortRains",
            "--crop",
            "Maize",
            "--stat",
            "WRSI_Outlook_Anomaly",
            "--date",
            "2026-12-05",
            "-o",
            str(tmp_path / "w.png"),
        )


# with_forecast recent windows, SubC, bias-corrected SubC, heat monitor
def test_recent_with_forecast_adds_three_pentads(mod):
    _, name, _ = mod.resolve(
        "early-estimate-recent",
        "africa_southern",
        None,
        None,
        "Anomaly",
        "with_forecast",
        18,
        None,
        None,
    )
    assert name == "Anomaly_21PentAccum_Current.png"
    with pytest.raises(mod.UsageError):
        mod.resolve(
            "early-estimate-recent",
            "africa_southern",
            None,
            None,
            "Anomaly",
            "with_forecast",
            1,
            None,
            None,
        )


def test_subc_dated_takes_init_on_or_before(mod, monkeypatch, tmp_path):
    arch = f"{mod.SUBC}/30_day/southern_africa/archive/"
    seen = _serve(mod, monkeypatch, {arch: ["20261201/", "20261208/", "20261215/"]})
    run_skill(
        mod.fetch,
        "--product",
        "subc",
        "--region",
        "southern_africa",
        "--window",
        "30",
        "--date",
        "2026-12-10",
        "-o",
        str(tmp_path / "s.png"),
    )
    assert seen[-1] == arch + "20261208/pr_mme_30d_southern_africa_20261208.png"


def test_subc_bc_falls_back_a_week(mod, monkeypatch, tmp_path):
    plots = f"{mod.BASE}/SubX/Plots/"
    seen = _serve(
        mod,
        monkeypatch,
        {
            plots: ["2026-12-10/", "2026-12-17/"],
            plots + "2026-12-17/": ["EA_total_rainfall_2026-12-17_to_2027-01-16.png"],
            plots + "2026-12-10/": ["SA_total_rainfall_anomaly_2026-12-10_to_2027-01-09.png"],
        },
    )
    run_skill(mod.fetch, "--product", "subc-bc", "--region", "SA", "-o", str(tmp_path / "b.png"))
    assert seen[-1].endswith("2026-12-10/SA_total_rainfall_anomaly_2026-12-10_to_2027-01-09.png")


def test_heat_monitor_latest_and_forecast(mod):
    _, name, _ = mod.resolve(
        "heat-monitor", None, None, None, "AgriHeat", "observed", 3, None, None
    )
    assert name == "AgriHeat-3pentad.png"
    folder, name, _ = mod.resolve(
        "heat-monitor", None, None, None, "GlobalHeat", "with_forecast", None, None, "T80dry"
    )
    assert (
        folder.endswith("/Tmax/Forecast/Latest/")
        and name == "GlobalHeat_15-day_forecast_T80dry.png"
    )
