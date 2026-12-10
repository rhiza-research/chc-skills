"""Tests for chirps-gefs-fetch (small synthetic GeoTIFFs; transport mocked, no network)."""

from __future__ import annotations

import datetime as dt
import shutil

import numpy as np
import pytest
import xarray as xr
from conftest import load_skill, run_skill

rasterio = pytest.importorskip("rasterio")
from rasterio.transform import from_origin

KENYA = "5.5/33.5/-5/42.5"


@pytest.fixture(scope="module")
def mod():
    return load_skill("chirps-gefs-fetch", "fetch")


def _write_tif(path, value, *, region="global", res=1.0, missing=None):
    """A coarse stand-in for a CHIRPS-GEFS file: same origin, 1 deg cells, -9999 for missing."""
    west, north, width, height = (-180, 60, 360, 120) if region == "global" else (-20, 40, 75, 80)
    data = np.full((int(height / res), int(width / res)), value, dtype="float32")
    if missing is not None:
        data[missing] = -9999.0
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=data.shape[0],
        width=data.shape[1],
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=from_origin(west, north, res, res),
    ) as dst:
        dst.write(data, 1)
    return str(path)


@pytest.fixture
def archive(mod, monkeypatch, tmp_path):
    """Map relative archive paths to local GeoTIFFs; record every path asked for."""
    files: dict[str, str] = {}
    asked: list[str] = []

    src = tmp_path / "archive"
    src.mkdir()

    def add(rel, value, **kw):
        files[rel] = _write_tif(src / rel.replace("/", "_"), value, **kw)

    def fake_open(rel, protocol, tmp):
        asked.append(rel)
        if rel not in files:
            raise mod._Missing(rel)
        # Like an FTP download: a copy in the skill's temp folder, which it deletes after reading.
        dest = tmp / rel.replace("/", "_")
        shutil.copyfile(files[rel], dest)
        return str(dest)

    monkeypatch.setattr(mod, "open_source", fake_open)
    return add, asked


def _run(mod, tmp_path, *argv):
    out = tmp_path / "out.zarr"
    run_skill(mod.fetch, *argv, "-o", str(out))
    return xr.open_zarr(out)


# --- plan / calendar ---------------------------------------------------------------------------


def test_daily_plan_lists_16_valid_days(mod):
    jobs = mod.plan("daily", dt.date(2026, 11, 9), 0, "data", "global")
    assert len(jobs) == 16
    assert jobs[0][1] == ["daily/global/2026/11/09/c3g_2026.11.09.tif"]
    assert jobs[-1][1] == ["daily/global/2026/11/09/c3g_2026.11.24.tif"]
    assert jobs[-1][0] == mod.Window(15, 1)


def test_running_total_prefers_africa_then_global(mod):
    [(window, paths)] = mod.plan("10day", dt.date(2026, 12, 9), 0, "anom", "africa")
    assert window == mod.Window(0, 10)
    assert paths == [
        "10_day/africa/anom/2026/c3g_anom_2026.12.09.tif",
        "10_day/global/anom/2026/c3g_anom_2026.12.09.tif",
    ]


def test_pentad_leads_follow_the_readme_example(mod):
    init = dt.date(2026, 11, 6)
    names = [mod.plan("pentad", init, lead, "data", "global")[0][1][0] for lead in (0, 1, 2)]
    assert names == [
        "pentad_lead_0/global/data/c3g_2026.11.2.tif",
        "pentad_lead_1/global/data/c3g_2026.11.3.tif",
        "pentad_lead_2/global/data/c3g_2026.11.4.tif",
    ]


def test_pentad_six_runs_to_month_end_and_leads_cross_the_year(mod):
    init = dt.date(2026, 12, 26)
    [(w0, p0)] = mod.plan("pentad", init, 0, "data", "global")
    [(w1, p1)] = mod.plan("pentad", init, 1, "data", "global")
    assert w0 == mod.Window(0, 6) and p0[0].endswith("c3g_2026.12.6.tif")
    assert w1 == mod.Window(6, 5) and p1[0].endswith("c3g_2027.01.1.tif")


def test_dekad_three_in_february_and_africa_totals_only(mod):
    [(window, paths)] = mod.plan("dekad", dt.date(2028, 2, 21), 0, "data", "africa")
    assert window == mod.Window(0, 9)  # 2028 is a leap year: 21-29 Feb
    assert paths[0] == "dekad_lead_0/africa/data/c3g_2028.02.3.tif"
    [(_, anom)] = mod.plan("dekad", dt.date(2028, 2, 21), 0, "anom", "africa")
    assert anom == ["dekad_lead_0/global/anom/c3g_anom_2028.02.3.tif"]


@pytest.mark.parametrize(
    ("bbox", "region"),
    [
        (None, "global"),
        ((5.5, 33.5, -5.0, 42.5), "africa"),
        ((45.0, 33.5, -5.0, 42.5), "global"),  # north of the Africa files
        ((5.0, 50.0, -5.0, 70.0), "global"),  # east of 55E
    ],
)
def test_region_choice(mod, bbox, region):
    assert mod._region_for(bbox) == region


# --- fetch -------------------------------------------------------------------------------------


def test_daily_fetch_end_to_end(mod, archive, tmp_path):
    add, asked = archive
    for k in range(16):
        day = dt.date(2026, 12, 9) + dt.timedelta(days=k)
        add(f"daily/global/2026/12/09/c3g_{day:%Y.%m.%d}.tif", float(k), missing=(55, 215))
    ds = _run(mod, tmp_path, "--date", "2026-12-09", "--bbox", KENYA)

    assert dict(ds.sizes) == {"step": 16, "latitude": 11, "longitude": 10}
    assert ds["step"].values[-1] == np.timedelta64(15, "D")
    assert str(ds["valid_time"].values[1])[:10] == "2026-12-10"
    assert str(ds["time"].values)[:10] == "2026-12-09"
    assert (np.diff(ds["latitude"].values) > 0).all()
    assert ds["latitude"].values[0] == pytest.approx(-4.5)  # -6..-5 only touches the box
    assert ds["precip"].attrs["units"] == "mm day-1"
    assert ds["precip"].attrs["data_interval"] == "1 day"
    assert "aggregation_period" not in ds["precip"].attrs
    assert float(ds["precip"].isel(step=3).max()) == pytest.approx(3.0)
    # row 55 = 4.5N, col 215 = 35.5E is -9999 in the source
    assert np.isnan(float(ds["precip"].isel(step=0).sel(latitude=4.5, longitude=35.5)))
    assert ds.attrs["weather_skills_source"] == "chirps-gefs"
    assert ds.attrs["source_region"] == "africa"  # daily has no africa files, but the box is inside
    assert all(rel.startswith("daily/global/") for rel in asked)


def test_running_total_becomes_rate_with_anomaly_from_africa(mod, archive, tmp_path):
    add, asked = archive
    add("05_day/africa/data/2026/c3g_2026.12.09.tif", 50.0, region="africa")
    add("05_day/africa/anom/2026/c3g_anom_2026.12.09.tif", -10.0, region="africa")
    ds = _run(
        mod, tmp_path, "--date", "2026-12-09", "--product", "5day", "--bbox", KENYA,
        "-v", "precip", "-v", "precip_anomaly",
    )  # fmt: skip
    assert ds.sizes["step"] == 1 and ds["step"].values[0] == np.timedelta64(0, "ns")
    assert float(ds["precip"].mean()) == pytest.approx(10.0)
    assert float(ds["precip_anomaly"].mean()) == pytest.approx(-2.0)  # negative anomaly is data
    for var in ("precip", "precip_anomaly"):
        assert ds[var].attrs["aggregation_period"] == "5 day"
        assert ds[var].attrs["cell_methods"] == "time: mean"
    assert "standard_name" not in ds["precip_anomaly"].attrs
    assert not any("/global/" in rel for rel in asked)


def test_africa_missing_falls_back_to_global(mod, archive, tmp_path):
    add, asked = archive
    add("15_day/global/data/2026/c3g_2026.12.09.tif", 30.0)
    ds = _run(mod, tmp_path, "--date", "2026-12-09", "--product", "15day", "--bbox", KENYA)
    assert asked[0].startswith("15_day/africa/") and asked[1].startswith("15_day/global/")
    assert float(ds["precip"].mean()) == pytest.approx(2.0)
    assert ds.sizes["latitude"] == 11


def test_pentad_lead_step_and_window(mod, archive, tmp_path):
    add, _ = archive
    add("pentad_lead_1/global/data/c3g_2027.01.1.tif", 25.0)
    ds = _run(
        mod, tmp_path, "--date", "2026-12-26", "--product", "pentad", "--lead", "1",
        "--bbox", KENYA,
    )  # fmt: skip
    assert ds["step"].values[0] == np.timedelta64(6, "D")
    assert str(ds["valid_time"].values[0])[:10] == "2027-01-01"
    assert ds["precip"].attrs["aggregation_period"] == "5 day"
    assert float(ds["precip"].mean()) == pytest.approx(5.0)
    assert ds.attrs["lead"] == 1


def test_bbox_keeps_overlapping_cells_but_not_touching_ones(mod, archive, tmp_path):
    add, _ = archive
    add("16_day/2026/12/c3g_2026.12.09.tif", 16.0)
    # 1 deg cells: 0.5-2.0E overlaps cells 0-1E and 1-2E; 2.0E only touches 2-3E.
    ds = _run(mod, tmp_path, "--date", "2026-12-09", "--product", "16day", "--bbox", "1/0.5/-1/2")
    assert ds["longitude"].values.tolist() == [0.5, 1.5]
    assert ds["latitude"].values.tolist() == [-0.5, 0.5]


def test_bbox_across_the_antimeridian(mod, archive, tmp_path):
    add, _ = archive
    add("16_day/2026/12/c3g_2026.12.09.tif", 16.0)
    ds = _run(
        mod, tmp_path, "--date", "2026-12-09", "--product", "16day", "--bbox", "1/178/-1/-178"
    )
    assert ds["longitude"].values.tolist() == [178.5, 179.5, 180.5, 181.5]


def test_bbox_outside_the_grid(mod, archive, tmp_path):
    add, _ = archive
    add("16_day/2026/12/c3g_2026.12.09.tif", 16.0)
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, "--date", "2026-12-09", "--product", "16day", "--bbox", "80/0/70/10")
    assert exc.value.code != 0


def test_missing_file_is_a_data_error(mod, archive, tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, "--date", "2026-12-09", "--product", "16day")
    assert exc.value.code != 0
    assert "not found" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["--date", "2020-06-01"],
        ["--date", "2000-12-31"],
        ["--date", "2026-12-09", "-v", "precip_anomaly"],  # daily has no anomaly
        ["--date", "2026-12-07", "--product", "pentad"],  # not a pentad start
        ["--date", "2026-12-06", "--product", "pentad", "--lead", "3"],
        ["--date", "2026-12-11", "--product", "dekad", "--lead", "1"],
        ["--date", "2026-12-09", "--product", "5day", "--lead", "1"],
        ["--date", "2026-12-09", "-v", "tp"],
    ],
)
def test_usage_errors(mod, archive, tmp_path, argv):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, *argv)
    assert exc.value.code != 0


# --- probe -------------------------------------------------------------------------------------


def _fake_tree(tree):
    def list_dir(rel, protocol):
        return tree.get(rel.strip("/"), [])

    return list_dir


def test_probe_daily_skips_an_incomplete_folder(mod, monkeypatch, capsys):
    full = [f"c3g_2026.12.{d:02d}.tif" for d in range(9, 25)]
    tree = {
        "daily/global": ["2025", "2026", "created"],
        "daily/global/2026": ["11", "12"],
        "daily/global/2026/12": ["08", "09", "10"],
        "daily/global/2026/12/10": ["c3g_2026.12.10.tif"],  # still uploading
        "daily/global/2026/12/09": full,
    }
    monkeypatch.setattr(mod, "list_dir", _fake_tree(tree))
    run_skill(mod.fetch, "--probe-latest")
    assert capsys.readouterr().out.strip() == "2026-12-09"


def test_probe_pentad_steps_back_by_lead(mod, monkeypatch, capsys):
    tree = {
        "pentad_lead_2/global/data": ["c3g_2026.12.3.tif", "c3g_2026.12.4.tif", "g5_format"],
    }
    monkeypatch.setattr(mod, "list_dir", _fake_tree(tree))
    run_skill(mod.fetch, "--lead", "2", "--probe-latest", "pentad")
    assert capsys.readouterr().out.strip() == "2026-12-06"


def test_probe_running_total_and_none(mod, monkeypatch, capsys):
    tree = {
        "05_day/global/data": ["2025", "2026"],
        "05_day/global/data/2026": ["c3g_2026.12.08.tif", "c3g_2026.12.09.tif"],
    }
    monkeypatch.setattr(mod, "list_dir", _fake_tree(tree))
    run_skill(mod.fetch, "--probe-latest", "5day")
    assert capsys.readouterr().out.strip() == "2026-12-09"
    run_skill(mod.fetch, "--probe-latest", "dekad")
    assert capsys.readouterr().out.strip() == "none"


def test_https_listing_parser(mod, monkeypatch):
    html = (
        '<a href="?C=N&amp;O=D">Name</a><a href="/theme.css"></a><a href="../">Parent</a>'
        '<a href="2026/">2026/</a><a href="c3g_2026.12.1.tif">x</a>'
    )

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return html.encode()

    monkeypatch.setattr(mod.urllib.request, "urlopen", lambda req, **kw: Resp())
    assert mod.list_dir("dekad_lead_0/global/data", "https") == ["2026", "c3g_2026.12.1.tif"]
