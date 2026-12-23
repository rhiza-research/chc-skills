"""fewsnet-report-brief: the writer brief for a region."""

from __future__ import annotations

import pytest
from conftest import load_skill, run_skill


@pytest.fixture
def mod():
    return load_skill("fewsnet-report-brief", "brief")


def test_regions(mod):
    assert {"southern_africa", "east_africa", "west_africa"} <= set(mod.regions())


def test_parts(mod, capsys):
    run_skill(mod.brief, "--region", "east_africa", "--part", "style", "--part", "region")
    out = capsys.readouterr().out
    assert "<!-- part: style -->" in out and "<!-- part: region -->" in out
    assert "<!-- part: system -->" not in out


def test_unknown_region(mod, capsys):
    with pytest.raises(SystemExit):
        run_skill(mod.brief, "--region", "atlantis")
    assert "no region profile" in capsys.readouterr().err


def test_html_part(mod, capsys):
    run_skill(mod.brief, "--region", "southern_africa", "--part", "html")
    out = capsys.readouterr().out
    assert "<!-- part: html -->" in out
    assert "report-dashboard" in out and "Not an official FEWS NET product" in out
    assert '<section class="km">' in out
