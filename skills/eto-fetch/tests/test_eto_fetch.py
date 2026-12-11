"""Tests for eto-fetch: the PSL server is mocked with synthetic files of each format."""

from __future__ import annotations

import datetime as dt
import io

import numpy as np
import pytest
import xarray as xr
from conftest import load_skill, run_skill

LATS = np.arange(-89.5, 90.0, 0.5)[::20]  # a coarse subset is enough
LONS = np.arange(-180.0, 180.0, 0.625)[::40]


@pytest.fixture
def mod():
    return load_skill("eto-fetch", "fetch")


def _value(day: dt.date, ref: str) -> float:
    return day.day + (0.5 if ref == "ETrs" else 0.0)


def _hdf5(day, ref):
    """MERRA-2 style: netCDF-4, lat ascending, a 12 UTC time and a huge fill value."""
    data = np.full((LATS.size, LONS.size), _value(day, ref))
    data[0, 0] = 999999986991104.0
    ds = xr.Dataset(
        {ref: (("lat", "lon"), data)},
        coords={"lat": LATS, "lon": LONS, "time": np.datetime64(f"{day}T12:00", "ns")},
    )
    buf = io.BytesIO()
    ds.to_netcdf(buf, engine="h5netcdf")
    return buf.getvalue()


def _cdf3(day, ref):
    """Fine style: netCDF-3, (time, lat, lon), -9999 fill over the ocean."""
    data = np.full((1, LATS.size, LONS.size), _value(day, ref), dtype="float32")
    data[0, :, :2] = -9999.0
    ds = xr.Dataset(
        {ref: (("time", "lat", "lon"), data)},
        coords={"time": [np.datetime64(day, "ns")], "lat": LATS, "lon": LONS},
    )
    ds[ref].encoding["_FillValue"] = np.float32(-9999.0)
    buf = io.BytesIO()
    ds.to_netcdf(buf, engine="scipy")
    return buf.getvalue()


def _ascii(day, ref):
    """NCEP style: ESRI ASCII grid, 10 degree cells, north row first."""
    rows = np.full((18, 36), _value(day, ref))
    rows[0, :] = -999.0  # northernmost row is missing
    header = "ncols 36\nnrows 18\nxllcorner -180\nyllcorner -90\ncellsize 10\nnodata_value -999.\n"
    body = "\n".join(" ".join(f"{v:.6f}" for v in row) for row in rows)
    return (header + body).encode("ascii")


def _server(monkeypatch, mod, last=dt.date(2026, 8, 1)):
    calls = []

    def fake_get(url, *, missing_ok=False):
        calls.append(url)
        name = url.rsplit("/", 1)[-1]
        if not name:  # a year listing
            year = int(url.rstrip("/").rsplit("/", 1)[-1])
            if year > last.year:
                return None
            days = [last - dt.timedelta(days=k) for k in range(3)]
            return " ".join(f'href="ETos_{d:%Y%m%d}.nc"' for d in days).encode()
        stamp = name.split("_")[-1].split(".")[0]
        day = dt.date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:]))
        if day > last:
            return None
        ref = name[:4]
        if name.endswith(".asc"):
            return _ascii(day, ref)
        return _cdf3(day, ref) if "_fine_" in name else _hdf5(day, ref)

    monkeypatch.setattr(mod, "_get", fake_get)
    return calls


def test_merra2_box_and_variables(mod, monkeypatch, tmp_path):
    calls = _server(monkeypatch, mod)
    out = run_skill(
        mod.fetch,
        "--start-time", "2026-07-30",
        "--end-time", "2026-08-01",
        "--bbox", "40/-20/-40/60",
        "-v", "eto",
        "-v", "etr",
        "-o", str(tmp_path / "o.zarr"),
    )  # fmt: skip
    assert set(out.data_vars) == {"eto", "etr"}
    assert out.sizes["time"] == 3
    assert float(out.latitude.min()) >= -40 and float(out.latitude.max()) <= 40
    assert float(out.longitude.min()) >= -20 and float(out.longitude.max()) <= 60
    np.testing.assert_allclose(out["eto"].sel(time="2026-07-31").values, 31.0)
    np.testing.assert_allclose(out["etr"].sel(time="2026-07-31").values, 31.5)
    assert out["eto"].attrs["units"] == "mm day-1"
    assert out.attrs["weather_skills_source"] == "psl-refet"
    assert str(out.time.values[0])[:10] == "2026-07-30"
    assert any("ETrs_20260730.nc" in c for c in calls)


def test_fill_value_becomes_nan(mod, monkeypatch, tmp_path):
    _server(monkeypatch, mod)
    out = run_skill(
        mod.fetch, "--start-time", "2026-08-01", "--end-time", "2026-08-01",
        "-o", str(tmp_path / "o.zarr"),
    )  # fmt: skip
    eto = out["eto"].isel(time=0)
    assert np.isnan(float(eto.isel(latitude=0, longitude=0)))
    assert int(eto.isnull().sum()) == 1


def test_days_after_the_archive_are_dropped(mod, monkeypatch, tmp_path, capsys):
    _server(monkeypatch, mod, last=dt.date(2026, 8, 1))
    out = run_skill(
        mod.fetch, "--start-time", "2026-07-31", "--end-time", "2026-08-04",
        "-o", str(tmp_path / "o.zarr"),
    )  # fmt: skip
    assert out.sizes["time"] == 2
    assert "dropped 3 day(s)" in capsys.readouterr().err


def test_window_after_the_archive_exits_1(mod, monkeypatch, tmp_path):
    _server(monkeypatch, mod, last=dt.date(2026, 8, 1))
    with pytest.raises(SystemExit) as exc:
        run_skill(
            mod.fetch, "--start-time", "2026-09-01", "--end-time", "2026-09-02",
            "-o", str(tmp_path / "o.zarr"),
        )  # fmt: skip
    assert exc.value.code == 1


def test_fine_product_reads_netcdf3(mod, monkeypatch, tmp_path):
    _server(monkeypatch, mod)
    out = run_skill(
        mod.fetch, "--product", "merra2-fine", "--start-time", "2026-08-01",
        "--end-time", "2026-08-01", "-o", str(tmp_path / "o.zarr"),
    )  # fmt: skip
    eto = out["eto"].isel(time=0)
    assert np.isnan(eto.isel(longitude=0)).all()
    np.testing.assert_allclose(eto.isel(longitude=slice(2, None)).values, 1.0)


def test_ncep_ascii_rows_flipped_and_etr_only(mod, monkeypatch, tmp_path):
    _server(monkeypatch, mod)
    out = run_skill(
        mod.fetch, "--product", "ncep", "--start-time", "2026-08-01",
        "--end-time", "2026-08-01", "-o", str(tmp_path / "o.zarr"),
    )  # fmt: skip
    etr = out["etr"].isel(time=0)
    assert float(etr.latitude[0]) == -85.0 and float(etr.latitude[-1]) == 85.0
    assert np.isnan(etr.isel(latitude=-1)).all()  # the missing north row ends up last
    np.testing.assert_allclose(etr.isel(latitude=0).values, 1.5)
    with pytest.raises(SystemExit) as exc:
        run_skill(
            mod.fetch, "--product", "ncep", "-v", "eto", "--start-time", "2026-08-01",
            "--end-time", "2026-08-01", "-o", str(tmp_path / "x.zarr"),
        )  # fmt: skip
    assert exc.value.code == 2


def test_antimeridian_bbox(mod, monkeypatch, tmp_path):
    _server(monkeypatch, mod)
    out = run_skill(
        mod.fetch, "--start-time", "2026-08-01", "--end-time", "2026-08-01",
        "--bbox", "10/150/-10/-150", "-o", str(tmp_path / "o.zarr"),
    )  # fmt: skip
    lon = out.longitude.values
    assert np.all(np.diff(lon) > 0) and lon.min() >= 150 and lon.max() <= 210


def test_probe_latest(mod, monkeypatch, capsys):
    _server(monkeypatch, mod, last=dt.date(2026, 8, 1))
    run_skill(mod.fetch, "--probe-latest")
    assert capsys.readouterr().out.strip() == "2026-08-01"
