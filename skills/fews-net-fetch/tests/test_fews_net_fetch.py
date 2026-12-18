"""Tests for fews-net-fetch: the USGS server is mocked with synthetic zipped GeoTIFFs."""

from __future__ import annotations

import datetime as dt
import io
import zipfile

import numpy as np
import pytest
import xarray as xr
from conftest import load_skill, run_skill

WRSI_LAYERS = ("do", "eo", "er", "ep", "dw", "dl", "dt", "dd")


@pytest.fixture
def mod():
    return load_skill("fews-net-fetch", "fetch")


def _tif(values, west, north, res, dtype, nodata):
    import rasterio
    from rasterio.transform import from_origin

    buf = io.BytesIO()
    profile = {
        "driver": "GTiff",
        "width": values.shape[1],
        "height": values.shape[0],
        "count": 1,
        "dtype": dtype,
        "crs": "EPSG:4326",
        "transform": from_origin(west, north, res, res),
        "nodata": nodata,
    }
    with rasterio.MemoryFile() as mem:
        with mem.open(**profile) as dst:
            dst.write(values.astype(dtype), 1)
        buf.write(mem.read())
    return buf.getvalue()


def _zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, blob in members.items():
            zf.writestr(name, blob)
    return buf.getvalue()


def _wrsi_zip(year, dekad):
    """0.1 degree grid, 10 x 10 cells from 0..1E, -1..0N, with every code in row 0."""
    members = {}
    for code in WRSI_LAYERS:
        a = np.full((10, 10), 80 + dekad % 10, dtype="int16")
        if code == "dt":
            a[:] = 30
            a[0, 1] = 60
        elif code == "dd":
            a[:] = 102
            a[0, 1] = 150
        else:
            a[0, 1] = 253
            a[0, 2] = 254
        a[0, 0] = -9999
        members[f"w{year}{dekad:02d}{code}.tif"] = _tif(a, 0.0, 0.0, 0.1, "int16", -9999)
    members["wrsi.clr"] = b"0 0 255 255 255 N/A\n"
    return _zip(members)


def _ndvi_zip(year, dekad, suffix):
    a = np.full((40, 40), 160, dtype="uint8")
    a[:, :2] = 255
    a[0, 2] = 0
    a[20:, 20:] = 120
    # Only the newest dekad carries the extra "m" in the GeoTIFF name.
    m = "m" if (year, dekad) == (2026, 33) else ""
    name = f"sa{year}{dekad:02d}{suffix}{m}.tif"
    return _zip({name: _tif(a, 0.0, 0.0, 0.25, "uint8", 255)})


@pytest.fixture
def server(mod, monkeypatch):
    calls = []

    def fake_get(url, *, missing_ok=False):
        calls.append(url)
        name = url.rstrip("/").rsplit("/", 1)[-1]
        if url.endswith("/"):  # directory listing
            return b'<a href="w202632sa.zip">x</a><a href="w202633sa.zip">x</a>' + (
                b'<a href="sa202633ltmean.zip">x</a><a href="sa202501ltmean.zip">x</a>'
            )
        if name.startswith("w"):
            year, dekad = int(name[1:5]), int(name[5:7])
            if 15 <= dekad <= 27:  # out of season
                return None
            return _wrsi_zip(year, dekad)
        year, dekad = int(name[2:6]), int(name[6:8])
        suffix = name[8:].removesuffix(".zip")
        return _ndvi_zip(year, dekad, suffix)

    monkeypatch.setattr(mod, "_get", fake_get)
    return calls


def test_dekad_helpers(mod):
    assert mod.dekad_index(dt.date(2026, 1, 10)) == 1
    assert mod.dekad_index(dt.date(2026, 1, 11)) == 2
    assert mod.dekad_index(dt.date(2026, 2, 28)) == 6
    assert mod.dekad_index(dt.date(2026, 12, 31)) == 36
    assert mod.dekad_start(2026, 33) == dt.date(2026, 11, 21)
    assert mod.dekad_end(2026, 36) == dt.date(2027, 1, 1)
    assert mod.dekads_between(dt.date(2026, 12, 25), dt.date(2027, 1, 5)) == [(2026, 36), (2027, 1)]


def test_wrsi_layers_and_status(mod, server, tmp_path):
    out = tmp_path / "w.zarr"
    run_skill(
        mod.fetch,
        "--start-time", "2026-11-01", "--end-time", "2026-11-30",
        "-v", "wrsi", "-v", "sos", "-v", "sos_anomaly", "-v", "wrsi_anomaly",
        "-o", str(out),
    )  # fmt: skip
    ds = xr.open_zarr(out)
    assert ds.sizes["time"] == 3
    assert list(ds["dekad"].values) == [31, 32, 33]
    assert ds["time"].values[0] == np.datetime64("2026-11-01")
    assert ds["time_bounds"].values[-1, 1] == np.datetime64("2026-12-01")
    assert ds.attrs["weather_skills_source"] == "fews-net"
    # Latitude runs south to north: the file's top row (north, codes) is last.
    assert ds["latitude"].values[0] < ds["latitude"].values[-1]
    top = ds.isel(time=2, latitude=-1)
    assert np.isnan(top["wrsi"].values[0]) and np.isnan(top["season_status"].values[0])
    assert np.isnan(top["wrsi"].values[1]) and top["season_status"].values[1] == 1
    assert np.isnan(top["wrsi"].values[2]) and top["season_status"].values[2] == 2
    assert top["wrsi"].values[3] == 83 and top["season_status"].values[3] == 0
    assert top["sos"].values[3] == 30 and np.isnan(top["sos"].values[1])
    assert top["sos_anomaly"].values[3] == 2 and np.isnan(top["sos_anomaly"].values[1])
    assert ds["wrsi"].attrs["units"] == "%"
    # One zip per dekad serves every layer.
    assert len([u for u in server if u.endswith(".zip")]) == 3


def test_wrsi_out_of_season_dekads_skipped(mod, server, tmp_path):
    out = tmp_path / "w.zarr"
    run_skill(
        mod.fetch, "--start-time", "2026-05-01", "--end-time", "2026-05-31", "-o", str(out)
    )  # dekads 13-15; 15 is out of season in the mock
    ds = xr.open_zarr(out)
    assert list(ds["dekad"].values) == [13, 14]


def test_wrsi_none_in_window_exits_1(mod, server, tmp_path):
    with pytest.raises(SystemExit) as exc:
        run_skill(
            mod.fetch, "--start-time", "2026-06-01", "--end-time", "2026-06-30",
            "-o", str(tmp_path / "w.zarr"),
        )  # fmt: skip
    assert exc.value.code == 1


def test_ndvi_scaling_bbox_and_coarsen(mod, server, tmp_path):
    out = tmp_path / "n.zarr"
    run_skill(
        mod.fetch,
        "--start-time", "2026-11-21", "--end-time", "2026-11-30",
        "-v", "ndvi", "-v", "ndvi_pct_of_mean", "--bbox", "0/0/-10/10",
        "-o", str(out),
    )  # fmt: skip
    ds = xr.open_zarr(out)
    assert ds.sizes["latitude"] == 40 and "season_status" not in ds
    north = ds.isel(time=0, latitude=-1)
    assert np.isnan(north["ndvi"].values[0]) and np.isnan(north["ndvi"].values[2])
    assert north["ndvi"].values[3] == pytest.approx(0.6)
    assert north["ndvi_pct_of_mean"].values[3] == pytest.approx(160)
    south_east = ds.isel(time=0, latitude=0, longitude=-1)
    assert south_east["ndvi"].values == pytest.approx(0.2)
    zips = [u.rsplit("/", 1)[-1] for u in server if u.endswith(".zip")]
    assert sorted(zips) == ["sa202633.zip", "sa202633pct.zip"]
    assert "/percentofmean/" in next(u for u in server if u.endswith("pct.zip"))

    coarse = tmp_path / "c.zarr"
    run_skill(
        mod.fetch,
        "--start-time", "2026-11-21", "--end-time", "2026-11-30",
        "-v", "ndvi", "--coarsen", "4", "-o", str(coarse),
    )  # fmt: skip
    c = xr.open_zarr(coarse)
    assert c.sizes["latitude"] == 10 and c.sizes["longitude"] == 10
    # The first block column has two fill columns: the mean uses the valid cells only.
    assert c["ndvi"].isel(time=0, latitude=-1, longitude=0).values == pytest.approx(0.6)
    assert c["longitude"].values[0] == pytest.approx(0.5)


def test_ndvi_reads_both_member_names(mod, server, tmp_path):
    # Older dekads hold ea/sa{YYYY}{DD}ltmean.tif; only the newest has ...ltmeanm.tif.
    out = tmp_path / "a.zarr"
    run_skill(
        mod.fetch,
        "--start-time", "2026-10-01", "--end-time", "2026-11-30",
        "-v", "ndvi_anomaly", "--bbox", "0/0/-10/10", "-o", str(out),
    )  # fmt: skip
    ds = xr.open_zarr(out)
    assert list(ds["dekad"].values) == [28, 29, 30, 31, 32, 33]
    assert np.isfinite(ds["ndvi_anomaly"].isel(latitude=0, longitude=-1).values).all()


def test_ndvi_anomaly_decoding(mod):
    raw = np.array([[0, 70, 100, 130, 255]], dtype="uint8")
    values, status = mod.decode("ndvi_anomaly", raw)
    assert status is None
    np.testing.assert_allclose(values, [[np.nan, -0.3, 0.0, 0.3, np.nan]])


def test_probe_latest(mod, server, capsys):
    run_skill(mod.fetch, "--probe-latest")
    assert capsys.readouterr().out.strip() == "2026-11-21"
    run_skill(mod.fetch, "-v", "ndvi_anomaly", "--probe-latest")
    assert capsys.readouterr().out.strip() == "2026-11-21"
    assert any("/meananomaly/" in u for u in server)


@pytest.mark.parametrize(
    "argv",
    [
        ["-v", "wrsi", "-v", "ndvi"],
        ["--wrsi-season", "ee"],
        ["--region", "east", "--wrsi-season", "sa"],
        ["--coarsen", "0"],
    ],
)
def test_usage_errors_exit_2(mod, server, tmp_path, argv):
    with pytest.raises(SystemExit) as exc:
        run_skill(
            mod.fetch, "--start-time", "2026-11-01", "--end-time", "2026-11-30",
            *argv, "-o", str(tmp_path / "x.zarr"),
        )  # fmt: skip
    assert exc.value.code == 2


def test_east_season_url(mod, server, tmp_path):
    run_skill(
        mod.fetch, "--start-time", "2026-11-01", "--end-time", "2026-11-10",
        "--region", "east", "--wrsi-season", "et", "-o", str(tmp_path / "e.zarr"),
    )  # fmt: skip
    url = next(u for u in server if u.endswith(".zip"))
    assert url.endswith("/east/dekadal/wrsi-chirps-etos/eastt/downloads/dekadal/w202631et.zip")


def test_get_retries_a_dropped_download(mod, monkeypatch):
    import http.client

    reads = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            reads.append(1)
            if len(reads) == 1:
                raise http.client.IncompleteRead(b"partial", 100)
            return b"whole"

    monkeypatch.setattr(mod.urllib.request, "urlopen", lambda *a, **k: Resp())
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    assert mod._get("https://example.org/ea202628ltmean.zip") == b"whole"
    assert len(reads) == 2
