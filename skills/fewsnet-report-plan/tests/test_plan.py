"""fewsnet-report-plan: figure windows, recipes and refusals."""

from __future__ import annotations

import datetime as dt
import json

import pytest
from conftest import load_skill, run_skill


@pytest.fixture
def mod():
    return load_skill("fewsnet-report-plan", "plan")


def _plan(mod, tmp_path, region, date):
    out = tmp_path / "plan.json"
    run_skill(mod.plan, "--region", region, "--date", date, "-o", str(out))
    return json.loads(out.read_text(encoding="utf-8")), tmp_path


def _args(plan):
    return "\n".join(r["args"] for r in plan["run"])


def test_calendar_helpers(mod):
    assert mod.pentad_of(dt.date(2027, 3, 4)) == 13
    assert mod.last_pentad_end(dt.date(2027, 3, 2)) == dt.date(2027, 2, 28)
    assert mod.last_dekad(dt.date(2027, 3, 2)) == (dt.date(2027, 2, 21), dt.date(2027, 2, 28))


def test_southern_africa_march(mod, tmp_path):
    p, _ = _plan(mod, tmp_path, "southern_africa", "2027-03-04")
    args = _args(p)
    assert "Anomaly_30PentAccum_2027_p12.tif" in args  # 1 Oct-28 Feb
    assert "POA_18PentAccum_2027_p12.tif" in args  # 1 Dec-28 Feb
    assert [f["number"] for f in p["figures"]] == list(range(1, len(p["figures"]) + 1))
    assert all(r["skill"] for r in p["run"])
    assert "{" not in args  # every template variable filled
    assert p["facts_parts"] and all(x.startswith("facts/") for x in p["facts_parts"])


def test_east_africa_writes_zones(mod, tmp_path):
    p, d = _plan(mod, tmp_path, "east_africa", "2026-12-12")
    zones = json.loads((d / "zones.json").read_text(encoding="utf-8"))
    assert "Karamoja" in zones
    args = _args(p)
    assert "--groups zones.json" in args and "run=eastt" in args
    assert "context" in p and set(p["context"]) == {"enso", "iod"}


def test_east_africa_long_rains_use_usgs(mod, tmp_path):
    p, _ = _plan(mod, tmp_path, "east_africa", "2027-04-20")
    args = _args(p)
    assert "season=marmay" in args and "run=easte" in args and "oct_to_dec" not in args


def test_west_africa_off_season_refused(mod, tmp_path, capsys):
    with pytest.raises(SystemExit):
        _plan(mod, tmp_path, "west_africa", "2026-12-21")
    assert "No West Africa figure" in capsys.readouterr().err


def test_unknown_template_variable(mod):
    with pytest.raises(mod.UsageError):
        mod.fill("{no_such_var}", mod._Vars({}))


def test_prints_steps_and_show(mod, tmp_path, capsys):
    p, _ = _plan(mod, tmp_path, "southern_africa", "2027-03-04")
    out = capsys.readouterr().out
    assert f"STEP {len(p['run'])} [" in out and "STEP 1 [figure 1]" in out
    run_skill(mod.plan, "--show", str(tmp_path / "plan.json"), "--steps", "2-3")
    out = capsys.readouterr().out
    assert "STEP 2 [" in out and "STEP 3 [" in out and "STEP 4 [" not in out
    assert "--steps 4-" in out
