"""fewsnet-report-facts: assemble the pack from a plan and region-facts JSONs."""

from __future__ import annotations

import json

import pytest
from conftest import load_skill, run_skill


@pytest.fixture
def mod():
    return load_skill("fewsnet-report-facts", "assemble")


def _setup(tmp_path, with_part=True):
    plan = {
        "report": {"region": "Testland", "issue_date": "2027-03-04", "profile": "southern_africa"},
        "seasons": {"in_progress": ["main"]},
        "figures": [{"number": 1, "facts": "season_poa"}],
        "facts_parts": ["facts/season_poa.json"],
        "analyst_notes": [],
        "gaps": ["no field reports"],
        "notes_for_writer": ["region note"],
    }
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    if with_part:
        (tmp_path / "facts").mkdir()
        part = {
            "name": "season_poa",
            "describe": "rain as % of average",
            "units": "%",
            "source": "x.tif",
            "countries": [{"name": "Malawi", "mean": 81.4, "cells": 10, "valid_share": 1.0}],
            "admin_1": [
                {"name": "North", "country": "Malawi", "mean": 60.2, "valid_share": 0.9},
                {"name": "Tiny", "country": "Malawi", "mean": 5.0, "valid_share": 0.05},
            ],
            "lowest_admin_1": [{"name": "North", "mean": 60.2}],
            "highest_admin_1": [{"name": "North", "mean": 60.2}],
        }
        (tmp_path / "facts" / "season_poa.json").write_text(json.dumps(part), encoding="utf-8")
    return tmp_path / "plan.json"


def test_assemble(mod, tmp_path):
    out = tmp_path / "facts.json"
    run_skill(mod.assemble, "--plan", str(_setup(tmp_path)), "-o", str(out))
    pack = json.loads(out.read_text(encoding="utf-8"))
    block = pack["observations_and_forecasts"]["season_poa"]
    assert block["countries"] == [{"name": "Malawi", "mean": 81.4, "valid_share": 1.0}]
    assert block["admin_1_means"] == {"North (Malawi)": 60.2}  # Tiny is under --min-share
    assert "region note" in pack["notes_for_writer"] and pack["gaps"] == ["no field reports"]
    assert pack["context"] == {}


def test_missing_part(mod, tmp_path, capsys):
    with pytest.raises(SystemExit):
        run_skill(
            mod.assemble,
            "--plan",
            str(_setup(tmp_path, with_part=False)),
            "-o",
            str(tmp_path / "f.json"),
        )
    assert "missing" in capsys.readouterr().err


def test_show(mod, tmp_path, capsys):
    out = tmp_path / "facts.json"
    run_skill(mod.assemble, "--plan", str(_setup(tmp_path)), "-o", str(out))
    assert "- season_poa: rain as % of average" in capsys.readouterr().out
    run_skill(mod.assemble, "--show", str(out), "--block", "season_poa")
    text = capsys.readouterr().out
    assert '{"name": "Malawi", "mean": 81.4' in text and "North (Malawi)" in text
