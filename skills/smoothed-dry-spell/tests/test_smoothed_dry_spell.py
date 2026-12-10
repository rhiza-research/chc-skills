"""Tests for smoothed-dry-spell (synthetic daily rainfall; no network)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, run_skill, write_zarr


@pytest.fixture(scope="module")
def mod():
    return load_skill("smoothed-dry-spell", "dry_spell")


def _daily(
    series: dict[str, float], start="2020-09-01", end="2021-06-30", base=5.0, units="mm day-1"
):
    """Daily rain on a 1 x 2 grid: `base` everywhere except the given date ranges."""
    times = pd.date_range(start, end, freq="D")
    vals = np.full(len(times), base)
    for span, v in series.items():
        a, b = span.split("..")
        vals[(times >= a) & (times <= b)] = v
    data = np.stack([vals, vals], axis=1)[:, None, :]
    ds = xr.Dataset(
        {"precip": (("time", "latitude", "longitude"), data)},
        coords={"time": times, "latitude": [0.0], "longitude": [0.0, 1.0]},
    )
    ds["precip"].attrs["units"] = units
    return ds


def _run(mod, tmp_path, ds, *argv):
    n = len(list(tmp_path.glob("out*.zarr")))
    path = tmp_path / f"in{n}.zarr"
    write_zarr(ds, path)
    out = tmp_path / f"out{n}.zarr"
    run_skill(mod.smoothed_dry_spell, "-i", str(path), "-o", str(out), *argv)
    return xr.open_zarr(out)


SEASON = ("--season-start", "10-01", "--season-end", "04-30")


def test_window_sum_marks_gaps(mod):
    rain = np.array([[1.0], [np.nan], [2.0], [3.0], [4.0]])
    got = mod.window_sum(rain, np.array([0, 2]), 2)
    assert np.isnan(got[0, 0]) and got[1, 0] == 5.0


def test_spells_count_only_long_runs_after_start(mod):
    dry = np.array([1, 1, 1, 0, 1, 1, 1, 1, 1, 0, 1, 1], dtype=bool)[:, None]
    total, count, longest = mod.spells(dry, np.array([0]), 4)
    assert (total[0], count[0], longest[0]) == (5, 1, 5)
    total, _c, _l = mod.spells(dry, np.array([5]), 4)
    assert total[0] == 4  # the run is cut at the start


def test_a_short_shower_does_not_break_a_smoothed_spell(mod, tmp_path):
    # Wet start (onset on 1 Oct), then 30 dry days with one 4 mm shower on day 15.
    ds_in = _daily(
        {"2020-11-01..2020-11-30": 0.0, "2020-11-15..2020-11-15": 4.0},
        base=5.0,
    )
    ds = _run(mod, tmp_path, ds_in, *SEASON)
    v = ds.isel(time=0, latitude=0, longitude=0)
    assert int(v.onset_day) == 0
    # A day is dry when it and the next 9 days average < 1 mm/day: 31 Oct (one 5 mm day in
    # the window) to 22 Nov (one 5 mm December day). The shower adds only 0.4 mm/day.
    assert int(v.dry_spell_count) == 1
    assert int(v.longest_dry_spell) == 23 and int(v.dry_spell_days) == 23
    assert str(ds.time.values[0])[:10] == "2020-10-01"
    assert str(ds.time_bounds.values[0][1])[:10] == "2021-05-01"


def test_no_onset_gives_nan(mod, tmp_path):
    ds = _run(mod, tmp_path, _daily({}, base=0.5), *SEASON)
    v = ds.isel(time=0, latitude=0, longitude=0)
    assert np.isnan(v.onset_day) and np.isnan(v.dry_spell_days)
    ds = _run(mod, tmp_path, _daily({}, base=0.5), *SEASON, "--onset", "season-start")
    v = ds.isel(time=0, latitude=0, longitude=0)
    assert int(v.onset_day) == 0 and int(v.dry_spell_count) == 1


def test_dry_before_onset_is_not_counted(mod, tmp_path):
    # Dry October: onset on 27 Oct, whose 10-day window holds five 5 mm November days.
    # October's dryness before onset does not count.
    ds_in = _daily({"2020-09-01..2020-10-31": 0.0})
    ds = _run(mod, tmp_path, ds_in, *SEASON)
    v = ds.isel(time=0, latitude=0, longitude=0)
    assert int(v.onset_day) == 26 and int(v.dry_spell_days) == 0


def test_daily_totals_in_mm_are_accepted(mod, tmp_path):
    ds = _run(mod, tmp_path, _daily({}, units="mm"), *SEASON)
    assert int(ds.dry_spell_days.isel(time=0, latitude=0, longitude=0)) == 0


def test_season_running_past_the_data_is_partial(mod, tmp_path):
    ds = _run(mod, tmp_path, _daily({}, end="2021-01-31"), *SEASON)
    assert ds.attrs["partial_seasons"] == "2020-10-01"


def test_non_daily_input_is_refused(mod, tmp_path):
    times = pd.date_range("2000-01-01", periods=24, freq="MS")
    ds = xr.Dataset({"precip": ("time", np.ones(24))}, coords={"time": times})
    ds["precip"].attrs["units"] = "mm day-1"
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, ds, *SEASON)
    assert exc.value.code == 2
