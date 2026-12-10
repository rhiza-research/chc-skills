"""Tests for chirts-era5-fetch (sparse local HDF5 files and stubbed GeoTIFF reads; no network)."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pytest
import xarray as xr
from conftest import load_skill, run_skill

h5py = pytest.importorskip("h5py")

D = dt.date
CORE = "-15/26.5/-27/36"  # the southern Africa core domain: 240 x 190 cells


@pytest.fixture(scope="module")
def mod():
    return load_skill("chirts-era5-fetch", "fetch")


def _write_nc(path, dates, fill, probe=None):
    """A sparse stand-in for a CHIRTS-ERA5 NetCDF: full grid, only the core box written.

    ``fill(k)`` gives the value of time step k inside the box (None leaves it -9999).
    """
    with h5py.File(path, "w") as f:
        lat = f.create_dataset("latitude", data=np.round(-60 + 0.05 * (np.arange(2600) + 0.5), 4))
        f.create_dataset("longitude", data=np.round(-180 + 0.05 * (np.arange(7200) + 0.5), 4))
        t = f.create_dataset("time", data=[(d - D(1980, 1, 1)).days for d in dates], dtype="f4")
        t.attrs["units"] = b"days since 1980-1-1 0:0:0"
        temp = f.create_dataset(
            "temp",
            shape=(len(dates), 2600, 7200),
            dtype="f4",
            chunks=(8, 120, 200),
            fillvalue=-9999.0,
            compression="gzip",
        )
        rows = np.nonzero((lat[:] > -27) & (lat[:] < -15))[0]
        r0, r1 = rows[0], rows[-1] + 1
        for k in range(len(dates)):
            value = fill(k)
            if value is not None:
                block = np.full((r1 - r0, 190), value, dtype="f4")
                block[0, 0] = -9999.0  # one ocean cell
                temp[k, r0:r1, 4130:4320] = block
        if probe is not None:  # values at the probe cell, one per time step
            temp[: len(probe), 1179, 4000] = probe
    return str(path)


@pytest.fixture
def archive(mod, monkeypatch, tmp_path):
    """Serve relative archive paths from local HDF5 files; stub GeoTIFF reads by path."""
    ncs: dict[str, str] = {}
    tifs: dict[str, float] = {}
    asked: list[str] = []

    def add_nc(rel, dates, fill, probe=None):
        ncs[rel] = _write_nc(tmp_path / rel.replace("/", "_"), dates, fill, probe)

    def fake_open(rel):
        asked.append(rel)
        if rel not in ncs:
            raise mod._Missing(rel)
        return h5py.File(ncs[rel], "r")

    def fake_tif(rel, box):
        asked.append(rel)
        if rel not in tifs:
            return None
        return np.full((len(box.lats), len(box.lons)), tifs[rel], dtype="float32")

    monkeypatch.setattr(mod, "open_nc", fake_open)
    monkeypatch.setattr(mod, "read_tif", fake_tif)
    return add_nc, tifs, asked


def _run(mod, tmp_path, *argv):
    out = tmp_path / "out.zarr"
    run_skill(mod.fetch, *argv, "-o", str(out))
    return xr.open_zarr(out)


def _days(start, n):
    return [start + dt.timedelta(days=k) for k in range(n)]


# --- calendar and paths -------------------------------------------------------------------------


def test_pentad_six_runs_to_month_end(mod):
    assert mod.period_of("pentad", D(2026, 2, 27)) == mod.Period(D(2026, 2, 26), D(2026, 2, 28))
    assert mod.period_of("pentad", D(2026, 1, 31)) == mod.Period(D(2026, 1, 26), D(2026, 1, 31))
    assert mod.period_of("pentad", D(2026, 1, 10)) == mod.Period(D(2026, 1, 6), D(2026, 1, 10))


def test_periods_overlap_windows_and_dedupe(mod):
    ps = mod.periods("monthly", [(D(2015, 12, 15), D(2016, 1, 2)), (D(2016, 1, 20), D(2016, 2, 1))])
    assert [p.start for p in ps] == [D(2015, 12, 1), D(2016, 1, 1), D(2016, 2, 1)]


def test_archive_names(mod):
    assert mod.nc_path("tmin", "daily", 2025) == (
        "tmin/netcdf/daily/CHIRTS-ERA5.daily_Tmin.2025.nc"
    )
    assert mod.nc_path("tmax", "pentad", 2025) == (
        "tmax/netcdf/pentads/CHIRTS-ERA5.pentads_Tmax.2025.pentads.nc"
    )
    assert mod.tif_path("tmax", "daily", D(2025, 12, 31)) == (
        "tmax/tifs/daily/2025/CHIRTS-ERA5.daily_Tmax.2025.12.31.tif"
    )
    assert (
        mod.tif_path("heat_index", "pentad", D(2026, 10, 26)) == "hi/tifs/pentads/HI.2026.10.6.tif"
    )
    assert mod.tif_path("vpd", "monthly", D(2026, 8, 1)) == (
        "vpd/tifs/monthly/CHIRTS-ERA5vpd.2026.08.tif"
    )


def test_box_crossing_the_antimeridian(mod):
    box = mod.box_for((-15.0, 177.0, -20.0, -178.0))
    assert len(box.lons) == 100 and len(box.cols) == 2
    assert box.lons[0] == pytest.approx(177.025) and box.lons[-1] == pytest.approx(181.975)
    assert np.all(np.diff(box.lons) > 0)


def test_box_outside_the_grid_is_a_usage_error(mod):
    with pytest.raises(mod.UsageError):
        mod.box_for((-70.0, 0.0, -80.0, 10.0))


# --- fetch --------------------------------------------------------------------------------------


def test_daily_window_across_a_year_reads_both_files(mod, archive, tmp_path):
    add_nc, _tifs, asked = archive
    add_nc(
        "tmax/netcdf/daily/CHIRTS-ERA5.daily_Tmax.2025.nc",
        _days(D(2025, 1, 1), 365),
        lambda k: 20.0 + k / 100,
    )
    add_nc(
        "tmax/netcdf/daily/CHIRTS-ERA5.daily_Tmax.2026.nc",
        _days(D(2026, 1, 1), 365),
        lambda k: 30.0 + k,
    )
    ds = _run(
        mod, tmp_path, "--start-time", "2025-12-30", "--end-time", "2026-01-02", "--bbox", CORE
    )
    assert ds.sizes == {"time": 4, "latitude": 240, "longitude": 190}
    assert ds.latitude[0] < ds.latitude[-1]
    np.testing.assert_allclose(
        ds.tmax.isel(latitude=5, longitude=5).values, [23.63, 23.64, 30.0, 31.0], rtol=1e-5
    )
    assert np.isnan(ds.tmax.isel(time=0, latitude=0, longitude=0))  # the -9999 ocean cell
    assert ds.tmax.attrs["units"] == "degree_Celsius"
    assert ds.tmax.attrs["data_interval"] == "1 day"
    assert ds.tmax.attrs["cell_methods"] == "time: maximum"
    assert ds.attrs["weather_skills_source"] == "chirts-era5"
    assert len([a for a in asked if a.endswith(".nc")]) == 2


def test_trailing_unprocessed_days_are_dropped(mod, archive, tmp_path):
    add_nc, _tifs, _asked = archive
    # The current-year file runs to 31 Dec with -9999 after the last processed day (index 2).
    add_nc(
        "tmax/netcdf/daily/CHIRTS-ERA5.daily_Tmax.2026.nc",
        _days(D(2026, 1, 1), 365),
        lambda k: 30.0 if k <= 2 else None,
    )
    ds = _run(
        mod, tmp_path, "--start-time", "2026-01-01", "--end-time", "2026-01-10", "--bbox", CORE
    )
    assert [str(t)[:10] for t in ds.time.values] == ["2026-01-01", "2026-01-02", "2026-01-03"]


def test_unreadable_netcdf_falls_back_to_geotiffs(mod, archive, monkeypatch, tmp_path):
    _add_nc, tifs, asked = archive
    monkeypatch.setattr(mod, "_RETRY_WAIT_S", 0)

    def truncated(rel):
        asked.append(rel)
        raise OSError("Unable to synchronously open file (truncated file)")

    monkeypatch.setattr(mod, "open_nc", truncated)
    tifs["tmin/tifs/daily/2026/CHIRTS-ERA5.daily_Tmin.2026.01.01.tif"] = 15.0
    tifs["tmin/tifs/daily/2026/CHIRTS-ERA5.daily_Tmin.2026.01.02.tif"] = 16.0
    ds = _run(
        mod,
        tmp_path,
        "--start-time",
        "2026-01-01",
        "--end-time",
        "2026-01-02",
        "--bbox",
        CORE,
        "-v",
        "tmin",
    )
    np.testing.assert_allclose(ds.tmin.isel(latitude=0, longitude=0).values, [15.0, 16.0])


def test_rate_limited_netcdf_stops_instead_of_reading_geotiffs(mod, archive, monkeypatch, tmp_path):
    _add_nc, _tifs, asked = archive
    monkeypatch.setattr(mod, "_RETRY_WAIT_S", 0)
    errors = iter([OSError("HTTP 429 opening it"), TimeoutError()])  # the 2nd has no message

    def busy(rel):
        asked.append(rel)
        raise next(errors)

    monkeypatch.setattr(mod, "open_nc", busy)
    with pytest.raises(SystemExit) as exc:
        _run(
            mod, tmp_path, "--start-time", "2026-01-01", "--end-time", "2026-01-02", "--bbox", CORE
        )
    assert exc.value.code != 0
    assert not [a for a in asked if a.endswith(".tif")]


def test_part_year_pentad_netcdf_is_not_trusted(mod, archive, tmp_path):
    add_nc, tifs, _asked = archive
    # 60 entries labelled in sequence: in the archive these labels drift, so GeoTIFFs are used.
    starts = [
        mod.period_of("pentad", D(2026, m, s)).start
        for m in range(1, 11)
        for s in mod.PENTAD_STARTS
    ]
    add_nc("tmax/netcdf/pentads/CHIRTS-ERA5.pentads_Tmax.2026.pentads.nc", starts, lambda k: 99.0)
    tifs["tmax/tifs/pentads/CHIRTS-ERA5.pentads_Tmax.2026.10.5.tif"] = 33.0
    tifs["tmax/tifs/pentads/CHIRTS-ERA5.pentads_Tmax.2026.10.6.tif"] = 34.0
    ds = _run(
        mod,
        tmp_path,
        "--product",
        "pentad",
        "--start-time",
        "2026-10-21",
        "--end-time",
        "2026-10-31",
        "--bbox",
        CORE,
    )
    np.testing.assert_allclose(ds.tmax.isel(latitude=3, longitude=3).values, [33.0, 34.0])
    bounds = ds.time_bounds.values
    assert str(bounds[-1][0])[:10] == "2026-10-26" and str(bounds[-1][1])[:10] == "2026-11-01"
    assert "within days time: mean over days" in ds.tmax.attrs["cell_methods"]


def test_geotiff_variables_mark_missing_files(mod, archive, tmp_path):
    _add_nc, tifs, _asked = archive
    tifs["hi/tifs/daily/2026/HI.2026.11.20.tif"] = 31.0
    tifs["hi/tifs/daily/2026/HI.2026.11.22.tif"] = 33.0
    ds = _run(
        mod,
        tmp_path,
        "--start-time",
        "2026-11-20",
        "--end-time",
        "2026-11-22",
        "--bbox",
        CORE,
        "-v",
        "heat_index",
    )
    vals = ds.heat_index.isel(latitude=0, longitude=0).values
    assert vals[0] == 31.0 and np.isnan(vals[1]) and vals[2] == 33.0
    assert ds.attrs["missing_source_files"] == "heat_index: 2026-11-21"
    assert "cell_methods" not in ds.heat_index.attrs


def test_monthly_writes_calendar_bounds(mod, archive, tmp_path):
    add_nc, _tifs, _asked = archive
    months = [D(1980 + k // 12, k % 12 + 1, 1) for k in range(563)]
    add_nc("tmax/netcdf/monthly/CHIRTS-ERA5.monthly_Tmax.monthly.nc", months, lambda k: float(k))
    ds = _run(
        mod,
        tmp_path,
        "--product",
        "monthly",
        "--start-time",
        "2015-12-01",
        "--end-time",
        "2016-02-29",
        "--bbox",
        CORE,
    )
    assert [str(t)[:10] for t in ds.time.values] == ["2015-12-01", "2016-01-01", "2016-02-01"]
    assert str(ds.time_bounds.values[-1][1])[:10] == "2016-03-01"
    assert float(ds.tmax.isel(time=0, latitude=1, longitude=1)) == 431.0


def test_an_empty_result_is_a_data_error(mod, archive, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run(
            mod,
            tmp_path,
            "--start-time",
            "2026-01-01",
            "--end-time",
            "2026-01-02",
            "--bbox",
            CORE,
            "-v",
            "wbgt",
        )
    assert exc.value.code != 0


def test_blocks_append_and_hold_back_empty_steps(mod, archive, monkeypatch, tmp_path):
    add_nc, tifs, _asked = archive
    # Three steps per block: a gap at 4-5 Jan inside the record is kept, and the empty tail
    # after 8 Jan (in a later block) is dropped. Heat index is missing on 2 Jan only.
    monkeypatch.setattr(mod, "BLOCK_VALUES", 3 * 240 * 190 * 2)
    add_nc(
        "tmax/netcdf/daily/CHIRTS-ERA5.daily_Tmax.2026.nc",
        _days(D(2026, 1, 1), 365),
        lambda k: None if k in (3, 4) or k > 7 else float(k),
    )
    for d in (1, 3, 6, 7, 8):
        tifs[f"hi/tifs/daily/2026/HI.2026.01.{d:02d}.tif"] = 40.0
    for d in (4, 5):
        tifs[f"hi/tifs/daily/2026/HI.2026.01.{d:02d}.tif"] = np.nan
    ds = _run(
        mod,
        tmp_path,
        "--start-time",
        "2026-01-01",
        "--end-time",
        "2026-01-12",
        "--bbox",
        CORE,
        "-v",
        "tmax",
        "-v",
        "heat_index",
    )
    assert [str(t)[8:10] for t in ds.time.values] == [f"{d:02d}" for d in range(1, 9)]
    vals = ds.tmax.isel(latitude=1, longitude=1).values
    np.testing.assert_allclose(vals[[0, 1, 2, 5, 6, 7]], [0, 1, 2, 5, 6, 7])
    assert np.isnan(vals[3:5]).all()
    assert ds.attrs["missing_source_files"] == "heat_index: 2026-01-02"
    assert ds.tmax.attrs["data_interval"] == "1 day"


# --- probe --------------------------------------------------------------------------------------


def test_probe_reads_the_last_valid_day(mod, archive, monkeypatch, capsys):
    add_nc, _tifs, _asked = archive
    year = dt.datetime.now(dt.UTC).year
    start = D(year, 1, 1)
    assert (mod._PROBE_ROW, mod._PROBE_COL) == (1179, 4000)
    add_nc(
        f"tmax/netcdf/daily/CHIRTS-ERA5.daily_Tmax.{year}.nc",
        _days(start, 365),
        lambda k: None,
        probe=np.full(40, 25.0),
    )
    monkeypatch.setattr(mod, "list_dir", lambda rel: [])
    run_skill(mod.fetch, "--probe-latest")
    assert capsys.readouterr().out.strip() == (start + dt.timedelta(days=39)).isoformat()


def test_probe_of_a_geotiff_variable_uses_the_listing(mod, monkeypatch, capsys):
    listings = {
        "hi/tifs/pentads": ["HI.2026.10.3.tif", "HI.2026.10.6.tif", "HI.2026.09.6.tif"],
    }
    monkeypatch.setattr(mod, "list_dir", lambda rel: listings.get(rel, []))
    run_skill(mod.fetch, "--product", "pentad", "--probe-latest", "heat_index")
    assert capsys.readouterr().out.strip() == "2026-10-31"
