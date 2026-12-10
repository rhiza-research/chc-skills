"""Tests for chirts-gefs-fetch (sparse local HDF5 files; transport mocked, no network)."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pytest
import xarray as xr
from conftest import load_skill, run_skill

h5py = pytest.importorskip("h5py")

D = dt.date
CORE = "-15/26.5/-27/36"


@pytest.fixture(scope="module")
def mod():
    return load_skill("chirts-gefs-fetch", "fetch")


def _write_nc(path, name, init, leads=None, value=30.0):
    """A sparse stand-in for a CHIRTS-GEFS file: full grid, rows north to south, core box written."""
    with h5py.File(path, "w") as f:
        y = np.round(70 - 0.05 * (np.arange(2600) + 0.5), 4)
        f.create_dataset("Y", data=y)
        f.create_dataset("X", data=np.round(-180 + 0.05 * (np.arange(7200) + 0.5), 4))
        f.attrs["init_date"] = init.encode()
        rows = np.nonzero((y > -27) & (y < -15))[0]
        r0, r1 = rows[0], rows[-1] + 1
        if leads:
            f.create_dataset("L", data=np.arange(leads, dtype="f4"))
            var = f.create_dataset(
                name,
                shape=(leads, 2600, 7200),
                dtype="f4",
                chunks=(leads, 150, 300),
                fillvalue=np.nan,
            )
            for k in range(leads):
                var[k, r0:r1, 4130:4320] = value + k
        else:
            var = f.create_dataset(
                name, shape=(2600, 7200), dtype="f4", chunks=(600, 1200), fillvalue=np.nan
            )
            var[r0:r1, 4130:4320] = value
        # North-west corner of the box is ocean.
        if leads:
            var[:, r0, 4130] = np.nan
        else:
            var[r0, 4130] = np.nan
    return str(path)


@pytest.fixture
def archive(mod, monkeypatch, tmp_path):
    files: dict[str, str] = {}

    def add(rel, *args, **kw):
        files[rel] = _write_nc(tmp_path / rel.replace("/", "_"), *args, **kw)

    def fake_open(rel):
        if rel not in files:
            raise mod._Missing(rel)
        return h5py.File(files[rel], "r")

    monkeypatch.setattr(mod, "open_nc", fake_open)
    return add


def _run(mod, tmp_path, *argv):
    out = tmp_path / "out.zarr"
    run_skill(mod.fetch, *argv, "-o", str(out))
    return xr.open_zarr(out)


# --- plan ---------------------------------------------------------------------------------------


def test_daily_and_running_paths(mod):
    init = D(2026, 12, 8)
    assert mod.plan("daily", init, 0, "tmax_anomaly") == (
        None,
        "daily_16day/global/anom/netcdf/2026/12/ctg_tmax_2026.12.08.nc",
    )
    assert mod.plan("10day", init, 0, "tmax_zscore") == (
        mod.Window(0, 10),
        "10_day/global/zscore/netcdf/2026/12/ctg_tmax_2026.12.08.nc",
    )


def test_pentad_leads_name_the_target_period(mod):
    init = D(2026, 12, 6)
    names = [mod.plan("pentad", init, lead, "tmax")[1] for lead in (0, 1, 2)]
    assert names == [
        "pentad_lead_0/global/data/netcdf/2026/12/ctg_tmax_2026.12.2.nc",
        "pentad_lead_1/global/data/netcdf/2026/12/ctg_tmax_2026.12.3.nc",
        "pentad_lead_2/global/data/netcdf/2026/12/ctg_tmax_2026.12.4.nc",
    ]
    window, rel = mod.plan("pentad", D(2026, 12, 26), 1, "tmax")
    assert window == mod.Window(6, 5) and rel.endswith("2027/01/ctg_tmax_2027.01.1.nc")


def test_dekad_three_runs_to_month_end(mod):
    window, rel = mod.plan("dekad", D(2028, 2, 21), 0, "tmax")
    assert window == mod.Window(0, 9) and rel.endswith("2028/02/ctg_tmax_2028.02.3.nc")


@pytest.mark.parametrize(
    "product,date,lead",
    [
        ("pentad", D(2026, 12, 7), 0),
        ("pentad", D(2026, 12, 6), 3),
        ("dekad", D(2026, 12, 11), 1),
        ("daily", D(2026, 12, 8), 1),
        ("daily", D(2020, 6, 1), 0),
    ],
)
def test_bad_requests_are_usage_errors(mod, product, date, lead):
    with pytest.raises(mod.UsageError):
        mod._check_request(product, date, lead)


# --- fetch --------------------------------------------------------------------------------------


def test_daily_forecast_with_anomaly(mod, archive, tmp_path):
    archive(
        "daily_16day/global/data/netcdf/2026/12/ctg_tmax_2026.12.08.nc",
        "ctg_tmax",
        "2026.12.08",
        leads=16,
        value=30.0,
    )
    archive(
        "daily_16day/global/anom/netcdf/2026/12/ctg_tmax_2026.12.08.nc",
        "ctg_tmax_anom",
        "2026.12.08",
        leads=16,
        value=1.0,
    )
    ds = _run(
        mod, tmp_path, "--date", "2026-12-08", "--bbox", CORE, "-v", "tmax", "-v", "tmax_anomaly"
    )
    assert ds.sizes == {"step": 16, "latitude": 240, "longitude": 190}
    assert ds.latitude[0] < ds.latitude[-1]
    assert str(ds.time.values)[:10] == "2026-12-08"
    assert str(ds.valid_time.values[-1])[:10] == "2026-12-23"
    np.testing.assert_allclose(ds.tmax.isel(latitude=5, longitude=5).values[:3], [30, 31, 32])
    # The ocean corner sits at the box's north-west, i.e. the last latitude after sorting.
    assert np.isnan(ds.tmax.isel(step=0, latitude=-1, longitude=0))
    assert ds.tmax.attrs["units"] == "degree_Celsius"
    assert ds.tmax_anomaly.attrs["units"] == "delta_degC"
    assert ds.tmax.attrs["data_interval"] == "1 day"
    assert ds.attrs["weather_skills_source"] == "chirts-gefs"


def test_pentad_lead_is_one_step_at_the_window_start(mod, archive, tmp_path):
    archive(
        "pentad_lead_1/global/zscore/netcdf/2026/12/ctg_tmax_2026.12.3.nc",
        "ctg_tmax_zscore",
        "2026.12.3",
        value=1.5,
    )
    ds = _run(
        mod,
        tmp_path,
        "--date",
        "2026-12-06",
        "--product",
        "pentad",
        "--lead",
        "1",
        "--bbox",
        CORE,
        "-v",
        "tmax_zscore",
    )
    assert ds.sizes["step"] == 1
    assert str(ds.valid_time.values[0])[:10] == "2026-12-11"
    assert ds.tmax_zscore.attrs["units"] == "1"
    assert ds.tmax_zscore.attrs["data_interval"] == "5 day"
    assert ds.attrs["lead"] == 1


def test_a_missing_file_is_a_data_error(mod, archive, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, "--date", "2026-12-09", "--bbox", CORE)
    assert exc.value.code != 0


def test_a_file_for_another_init_is_refused(mod, archive, tmp_path):
    archive("05_day/global/data/netcdf/2026/12/ctg_tmax_2026.12.08.nc", "ctg_tmax", "2026.12.07")
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, "--date", "2026-12-08", "--product", "5day", "--bbox", CORE)
    assert exc.value.code != 0


# --- probe --------------------------------------------------------------------------------------


def test_probe_daily_and_pentad(mod, monkeypatch, capsys):
    listings = {
        "daily_16day/global/data/netcdf": ["2025", "2026"],
        "daily_16day/global/data/netcdf/2026": ["11", "12"],
        "daily_16day/global/data/netcdf/2026/12": [
            "ctg_tmax_2026.12.07.nc",
            "ctg_tmax_2026.12.08.nc",
        ],
        "pentad_lead_2/global/data/netcdf": ["2026"],
        "pentad_lead_2/global/data/netcdf/2026": ["12"],
        "pentad_lead_2/global/data/netcdf/2026/12": ["ctg_tmax_2026.12.4.nc"],
    }
    monkeypatch.setattr(mod, "list_dir", lambda rel: listings.get(rel, []))
    run_skill(mod.fetch, "--probe-latest")
    assert capsys.readouterr().out.strip() == "2026-12-08"
    run_skill(mod.fetch, "--lead", "2", "--probe-latest", "pentad")
    assert capsys.readouterr().out.strip() == "2026-12-06"


def test_a_busy_server_is_retried(mod, archive, monkeypatch, tmp_path):
    archive("15_day/global/data/netcdf/2026/12/ctg_tmax_2026.12.08.nc", "ctg_tmax", "2026.12.08")
    real_open = mod.open_nc
    calls = []

    def busy_once(rel):
        calls.append(rel)
        if len(calls) == 1:
            raise OSError(f"HTTP 429 opening {rel}")
        return real_open(rel)

    monkeypatch.setattr(mod, "open_nc", busy_once)
    monkeypatch.setattr(mod, "_RETRY_WAIT_S", 0)
    ds = _run(mod, tmp_path, "--date", "2026-12-08", "--product", "15day", "--bbox", CORE)
    assert len(calls) == 2
    assert ds.tmax.attrs["data_interval"] == "15 day"
