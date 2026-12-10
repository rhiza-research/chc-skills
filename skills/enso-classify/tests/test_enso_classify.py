"""Tests for enso-classify (synthetic RONI series; no network)."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, run_skill, write_zarr


@pytest.fixture(scope="module")
def mod():
    return load_skill("enso-classify", "classify")


def _roni(values: dict[str, float], start="2010-07", end="2014-06", base=0.0):
    """A monthly RONI series (time = middle month) with the given values at YYYY-MM keys."""
    times = pd.date_range(f"{start}-01", f"{end}-01", freq="MS")
    vals = np.full(len(times), base)
    for key, v in values.items():
        vals[times.get_loc(pd.Timestamp(f"{key}-01"))] = v
    da = xr.DataArray(vals, dims="time", coords={"time": times}, name="roni")
    da.attrs["units"] = "degree_Celsius"
    return da.to_dataset()


def _warm(year, peak):
    """A warm event from Jul `year` to Mar `year+1` (9 seasons) peaking in DJF."""
    out = {}
    months = pd.date_range(f"{year}-07-01", f"{year + 1}-03-01", freq="MS")
    for m in months:
        out[m.strftime("%Y-%m")] = 0.7
    out[f"{year + 1}-01"] = peak
    return out


def _run(mod, tmp_path, ds, *argv):
    path = tmp_path / "roni.zarr"
    write_zarr(ds, path)
    run_skill(mod.enso_classify, "-i", str(path), *argv)


def test_strength_classes(mod):
    assert [mod.strength_of(p) for p in (0.5, 0.99, 1.0, 1.49, 1.5, 2.0, 2.6)] == [
        1,
        1,
        2,
        2,
        3,
        4,
        4,
    ]


def test_short_runs_are_not_events(mod):
    vals = np.array([0, 0.8, 0.9, 0.8, 0.7, 0, -0.6, -0.6, -0.6, -0.6, -0.6, 0])
    events = mod.find_events(vals, 0.5, 5)
    assert len(events) == 1 and events[0].sign == -1 and events[0].first == 6


def test_a_run_at_the_end_is_kept_as_ongoing(mod):
    events = mod.find_events(np.array([0, 0, 0.6, 0.9]), 0.5, 5)
    assert len(events) == 1 and events[0].ongoing


def test_years_take_the_event_covering_djf(mod, tmp_path, capsys):
    vals = _warm(2010, 1.2) | _warm(2012, 2.3)
    vals |= {m: -0.8 for m in ("2011-10", "2011-11", "2011-12", "2012-01", "2012-02")}
    ds = _roni(vals, end="2014-06")
    _run(mod, tmp_path, ds, "--emit", "json")
    rows = {r["year"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows[2010]["phase"] == "el_nino" and rows[2010]["strength"] == "moderate"
    assert rows[2011]["phase"] == "la_nina" and rows[2011]["strength"] == "weak"
    assert rows[2012]["phase"] == "el_nino" and rows[2012]["strength"] == "very_strong"
    assert rows[2013]["phase"] == "neutral" and rows[2013]["djf_phase"] == "neutral"
    assert rows[2010]["djf"] == 1.2


def test_selection_by_phase_and_strength(mod, tmp_path, capsys):
    ds = _roni(_warm(2010, 0.8) | _warm(2012, 1.6), end="2014-06")
    _run(mod, tmp_path, ds, "--phase", "el_nino", "--min-strength", "moderate", "--emit", "years")
    assert capsys.readouterr().out.split() == ["2012"]


def test_djf_only_phase(mod, tmp_path, capsys):
    # A single DJF value at +0.6 is no event, but its DJF-only phase is El Niño.
    ds = _roni({"2011-01": 0.6}, end="2012-06")
    _run(mod, tmp_path, ds, "--phase", "el_nino", "--by", "djf", "--emit", "years")
    assert capsys.readouterr().out.split() == ["2010"]


def test_a_running_event_is_provisional(mod, tmp_path, capsys):
    # The series ends in Oct 2013 inside a developing warm event.
    vals = {m: 1.1 for m in ("2013-06", "2013-07", "2013-08", "2013-09", "2013-10")}
    ds = _roni(vals, end="2013-10")
    _run(mod, tmp_path, ds, "--phase", "el_nino", "--emit", "years")
    assert capsys.readouterr().out.split() == []
    _run(mod, tmp_path, ds, "--phase", "el_nino", "--include-provisional", "--emit", "years")
    assert capsys.readouterr().out.split() == ["2013"]


def test_non_monthly_input_is_refused(mod, tmp_path):
    times = pd.date_range("2010-01-01", periods=30, freq="W")
    ds = xr.Dataset({"roni": ("time", np.zeros(30))}, coords={"time": times})
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, ds)
    assert exc.value.code == 2
