"""Tests for reference-season."""

from __future__ import annotations

import numpy as np
import pytest
import xarray as xr
from conftest import load_skill, make_forecast, make_gridded, run_skill, write_zarr


@pytest.fixture(scope="module")
def mod():
    return load_skill("reference-season", "reference_season")


def _series(times, name="precip"):
    """Area-mean style series on the given dates."""
    t = np.array(times, dtype="datetime64[ns]")
    ds = xr.Dataset({name: ("time", np.arange(len(t), dtype=float) + 1.0)}, coords={"time": t})
    ds[name].attrs.update(units="mm day-1")
    ds["time"].attrs.update(standard_name="time", axis="T")
    return ds


def _run(mod, tmp_path, ds, *args):
    inp = write_zarr(ds, tmp_path / "in.zarr")
    out = tmp_path / "out.zarr"
    run_skill(mod.reference_season, "-i", str(inp), "-o", str(out), *args)
    return xr.open_zarr(out, consolidated=True).load()


def _dates(values):
    return [str(v)[:10] for v in np.asarray(values, dtype="datetime64[D]")]


def _exit_code(mod, tmp_path, ds, *args):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, ds, *args)
    return exc.value.code


def test_aug_dec_single_year(mod, tmp_path, capsys):
    out = _run(mod, tmp_path, _series(["1982-08-01", "1982-12-26"]), "--season-start", "08-01")
    assert _dates(out["time"].values) == ["1999-08-01", "1999-12-26"]
    assert set(out["season_year"].values.tolist()) == {1982}
    assert _dates(out["source_time"].values) == ["1982-08-01", "1982-12-26"]
    assert out["time"].attrs["reference_season"] == "true"
    assert out.attrs["reference_season_start"] == "08-01"
    assert out.attrs["reference_year"] == 1999
    assert out.attrs["reference_season_end"] == "2000-08-01"
    assert capsys.readouterr().out.strip() == "1982: 1982-08-01 -> 1999-08-01"
    np.testing.assert_array_equal(out["precip"].values, [1.0, 2.0])
    assert out["precip"].attrs["units"] == "mm day-1"


def test_crosses_new_year_no_wrap(mod, tmp_path):
    out = _run(mod, tmp_path, _series(["2026-12-29", "2027-01-05"]), "--season-start", "08-01")
    assert _dates(out["time"].values) == ["1999-12-29", "2000-01-05"]
    assert set(out["season_year"].values.tolist()) == {2026}


def test_leap_day_kept(mod, tmp_path):
    out = _run(mod, tmp_path, _series(["2024-02-29"]), "--season-start", "08-01")
    assert _dates(out["time"].values) == ["2000-02-29"]
    assert out["season_year"].values.tolist() == [2023]


def test_default_reference_year_jan_start(mod, tmp_path):
    out = _run(mod, tmp_path, _series(["2024-02-29"]), "--season-start", "01-01")
    assert _dates(out["time"].values) == ["2000-02-29"]
    assert out.attrs["reference_year"] == 2000


def test_weekly_bounds_length_kept(mod, tmp_path):
    ds = _series(["2023-02-25"])
    ds = ds.assign_coords(
        time_bounds=(("time", "nv"), np.array([["2023-02-25", "2023-03-04"]], "datetime64[ns]"))
    )
    ds["time"].attrs["bounds"] = "time_bounds"
    out = _run(mod, tmp_path, ds, "--season-start", "08-01")
    assert [_dates(r) for r in out["time_bounds"].values] == [["2000-02-25", "2000-03-03"]]
    assert out["time"].attrs["bounds"] == "time_bounds"


def test_label_keeps_position_in_cell(mod, tmp_path):
    ds = _series(["2023-03-03"])  # label at the end day of the week cell
    ds = ds.assign_coords(
        time_bounds=(("time", "nv"), np.array([["2023-02-25", "2023-03-04"]], "datetime64[ns]"))
    )
    out = _run(mod, tmp_path, ds, "--season-start", "08-01")
    assert _dates(out["time"].values) == ["2000-03-02"]


def test_multi_season_refused(mod, tmp_path, capsys):
    code = _exit_code(
        mod, tmp_path, _series(["2006-08-01", "2007-08-01"]), "--season-start", "08-01"
    )
    assert code == 2
    err = capsys.readouterr().err
    assert "2006" in err and "2007" in err and "--stack" in err


def test_multi_season_stacked(mod, tmp_path, capsys):
    ds = _series(["2006-08-01", "2006-08-08", "2007-08-01"])
    out = _run(mod, tmp_path, ds, "--season-start", "08-01", "--stack")
    assert dict(out["precip"].sizes) == {"season_year": 2, "time": 2}
    assert out["season_year"].values.tolist() == [2006, 2007]
    assert _dates(out["time"].values) == ["1999-08-01", "1999-08-08"]
    np.testing.assert_array_equal(out["precip"].sel(season_year=2006).values, [1.0, 2.0])
    second = out["precip"].sel(season_year=2007).values
    assert second[0] == 3.0 and np.isnan(second[1])
    assert out["source_time"].dims == ("season_year", "time")
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines == ["2006: 2006-08-01 -> 1999-08-01", "2007: 2007-08-01 -> 1999-08-01"]


def test_stacked_gridded_with_bounds(mod, tmp_path):
    a = make_gridded(n_time=2, start="2010-09-01")
    b = make_gridded(n_time=2, start="2011-09-01")
    ds = xr.concat([a, b], dim="time")
    starts = ds["time"].values
    ds = ds.assign_coords(
        time_bounds=(("time", "nv"), np.stack([starts, starts + np.timedelta64(1, "D")], 1))
    )
    ds["time"].attrs["bounds"] = "time_bounds"
    out = _run(mod, tmp_path, ds, "--season-start", "09-01", "--stack")
    assert out["precip"].dims == ("season_year", "time", "latitude", "longitude")
    assert out["time_bounds"].dims == ("time", "nv")
    assert _dates(out["time_bounds"].values[:, 1]) == ["1999-09-02", "1999-09-03"]


def test_step_axis_refused(mod, tmp_path, capsys):
    ds = make_forecast(n_step=6, members=3)
    assert _exit_code(mod, tmp_path, ds, "--season-start", "08-01") == 2
    assert "step-to-time" in capsys.readouterr().err


def test_init_axis_refused(mod, tmp_path, capsys):
    ds = _series(["2026-08-01", "2026-08-08"])
    ds["time"].attrs["standard_name"] = "forecast_reference_time"
    assert _exit_code(mod, tmp_path, ds, "--season-start", "08-01") == 2
    assert "step-to-time" in capsys.readouterr().err


def test_noleap_calendar_refused(mod, tmp_path, capsys):
    ds = _series(["2026-08-01", "2026-08-02"])
    ds = ds.convert_calendar("noleap")
    assert _exit_code(mod, tmp_path, ds, "--season-start", "08-01") == 2
    assert "convert-calendar" in capsys.readouterr().err


def test_standard_cftime_accepted(mod, tmp_path):
    ds = _series(["2026-08-01", "2026-08-02"]).convert_calendar("standard", use_cftime=True)
    out = _run(mod, tmp_path, ds, "--season-start", "08-01")
    assert _dates(out["time"].values) == ["1999-08-01", "1999-08-02"]


def test_feb29_non_leap_reference_drop(mod, tmp_path):
    ds = _series(["2024-02-28", "2024-02-29"])
    out = _run(
        mod, tmp_path, ds, "--season-start", "01-01", "--reference-year", "2001", "--feb29", "drop"
    )
    assert _dates(out["time"].values) == ["2001-02-28"]


def test_feb29_only_date_dropped_leaves_empty_axis(mod, tmp_path):
    ds = _series(["2024-02-29"])
    out = _run(
        mod, tmp_path, ds, "--season-start", "01-01", "--reference-year", "2001", "--feb29", "drop"
    )
    assert out.sizes["time"] == 0


def test_feb29_error_lists_dates(mod, tmp_path, capsys):
    ds = _series(["2024-02-29"])
    code = _exit_code(mod, tmp_path, ds, "--season-start", "01-01", "--reference-year", "2001")
    assert code == 2
    assert "2024-02-29" in capsys.readouterr().err


def test_feb29_feb28_collision_refused(mod, tmp_path):
    ds = _series(["2024-02-28", "2024-02-29"])
    args = ("--season-start", "01-01", "--reference-year", "2001", "--feb29", "feb28")
    assert _exit_code(mod, tmp_path, ds, *args) == 2


def test_feb29_feb28_maps(mod, tmp_path):
    ds = _series(["2024-02-29"])
    args = ("--season-start", "01-01", "--reference-year", "2001", "--feb29", "feb28")
    out = _run(mod, tmp_path, ds, *args)
    assert _dates(out["time"].values) == ["2001-02-28"]


def test_season_start_feb29_refused(mod, tmp_path):
    assert _exit_code(mod, tmp_path, _series(["2024-03-01"]), "--season-start", "02-29") == 2


def test_long_cells_refused(mod, tmp_path):
    ds = _series(["2020-08-01"])
    ds["precip"].attrs["aggregation_period"] = "400 day"
    assert _exit_code(mod, tmp_path, ds, "--season-start", "08-01") == 2


def test_station_input_keeps_station_dim(mod, tmp_path):
    from conftest import make_point_obs

    ds = make_point_obs(n_time=3, start="2015-10-30")
    out = _run(mod, tmp_path, ds, "--season-start", "10-01")
    assert _dates(out["time"].values) == ["1999-10-30", "1999-10-31", "1999-11-01"]
    assert "point_id" in out["precip"].dims


@pytest.mark.parametrize(
    ("t", "start", "expected"),
    [("2026-07-31", (8, 1), 2025), ("2026-08-01", (8, 1), 2026), ("2027-01-05", (8, 1), 2026)],
)
def test_season_year_helper(mod, t, start, expected):
    import datetime as dt

    assert mod.season_year(dt.date.fromisoformat(t), *start) == expected


def _write_inputs(tmp_path, *datasets):
    return [write_zarr(d, tmp_path / f"in{n}.zarr") for n, d in enumerate(datasets)]


def test_several_inputs_paired_with_outputs(mod, tmp_path, capsys):
    a = _series(["1982-08-01", "1982-08-02"])
    b = _series(["2026-12-29", "2027-01-05"])
    paths = _write_inputs(tmp_path, a, b)
    outs = [tmp_path / "ref_a.zarr", tmp_path / "ref_b.zarr"]
    run_skill(
        mod.reference_season,
        "--season-start", "08-01",
        "-i", str(paths[0]), "-o", str(outs[0]),
        "-i", str(paths[1]), "-o", str(outs[1]),
    )  # fmt: skip
    ra = xr.open_zarr(outs[0], consolidated=True).load()
    rb = xr.open_zarr(outs[1], consolidated=True).load()
    assert _dates(ra["time"].values) == ["1999-08-01", "1999-08-02"]
    assert _dates(rb["time"].values) == ["1999-12-29", "2000-01-05"]
    assert ra["season_year"].values.tolist() == [1982, 1982]
    assert rb["season_year"].values.tolist() == [2026, 2026]
    assert "weather_skills_history" in ra.attrs and "weather_skills_history" in rb.attrs
    out = capsys.readouterr().out.strip().splitlines()
    assert out == [
        f"{paths[0]}: 1982: 1982-08-01 -> 1999-08-01",
        f"{paths[1]}: 2026: 2026-12-29 -> 1999-12-29",
    ]


def test_outputs_keep_their_own_attrs(mod, tmp_path):
    a = _series(["1982-08-01"])
    a.attrs["title"] = "analog"
    a["precip"].attrs["climatology_years"] = "1991-2020"
    b = _series(["2026-08-01"])
    paths = _write_inputs(tmp_path, a, b)
    outs = [tmp_path / "ra.zarr", tmp_path / "rb.zarr"]
    run_skill(
        mod.reference_season,
        "--season-start", "08-01",
        "-i", str(paths[0]), "-o", str(outs[0]),
        "-i", str(paths[1]), "-o", str(outs[1]),
    )  # fmt: skip
    ra = xr.open_zarr(outs[0], consolidated=True)
    rb = xr.open_zarr(outs[1], consolidated=True)
    assert ra.attrs["title"] == "analog"
    assert ra["precip"].attrs["climatology_years"] == "1991-2020"
    assert "title" not in rb.attrs
    assert "climatology_years" not in rb["precip"].attrs


def test_input_output_count_mismatch(mod, tmp_path, capsys):
    paths = _write_inputs(tmp_path, _series(["1982-08-01"]), _series(["1983-08-01"]))
    with pytest.raises(SystemExit) as exc:
        run_skill(
            mod.reference_season,
            "--season-start", "08-01",
            "-i", str(paths[0]), "-i", str(paths[1]), "-o", str(tmp_path / "o.zarr"),
        )  # fmt: skip
    assert exc.value.code == 2
    assert "one -o per -i" in capsys.readouterr().err


def test_refused_input_writes_nothing_and_is_named(mod, tmp_path, capsys):
    good = _series(["1982-08-01"])
    bad = _series(["2006-08-01", "2007-08-01"])  # two seasons, no --stack
    paths = _write_inputs(tmp_path, good, bad)
    outs = [tmp_path / "ra.zarr", tmp_path / "rb.zarr"]
    with pytest.raises(SystemExit) as exc:
        run_skill(
            mod.reference_season,
            "--season-start", "08-01",
            "-i", str(paths[0]), "-o", str(outs[0]),
            "-i", str(paths[1]), "-o", str(outs[1]),
        )  # fmt: skip
    assert exc.value.code == 2
    assert str(paths[1]) in capsys.readouterr().err
    assert not outs[0].exists() and not outs[1].exists()


def test_output_same_as_input_refused(mod, tmp_path):
    (path,) = _write_inputs(tmp_path, _series(["1982-08-01"]))
    with pytest.raises(SystemExit) as exc:
        run_skill(mod.reference_season, "--season-start", "08-01", "-i", str(path), "-o", str(path))
    assert exc.value.code == 2
