"""fewsnet-report-check: traceable numbers and figure references."""

from __future__ import annotations

import pytest
from conftest import load_skill


@pytest.fixture
def mod():
    return load_skill("fewsnet-report-check", "check")


PACK = {
    "figures": [{"number": 1}, {"number": 2}],
    "analyst_notes": [],
    "observations_and_forecasts": {"season_poa": {"countries": [{"name": "Malawi", "mean": 81.4}]}},
}


def _draft(body):
    return f"## Key Messages\n\nRain was below average.\n\n## Update\n\n{body}\n\n![Fig 1](a.png)\n\n![Fig 2](b.png)\n"


def test_clean_draft(mod):
    res = mod.check_draft(
        _draft("Malawi had 81 percent of average rain (Figure 1). The outlook is dry (Figure 2)."),
        PACK,
        None,
    )
    assert res["untraceable_numbers"] == []
    assert res["passed"], res["warnings"]


def test_untraceable_and_order(mod):
    res = mod.check_draft(
        _draft("The outlook is dry (Figure 2). Malawi had 64 percent of average (Figure 1)."),
        PACK,
        None,
    )
    assert res["untraceable_numbers"]
    assert any("out of order" in w for w in res["warnings"])
    assert not res["passed"]


def test_field_claims_without_notes(mod):
    res = mod.check_draft(_draft("Farmers reported poor crops (Figure 1) (Figure 2)."), PACK, None)
    assert any("field observations" in w for w in res["warnings"])


def test_saying_data_is_missing_is_not_a_claim(mod):
    md = _draft(
        "Planting progress is not known: no field reports were available (Figure 1) (Figure 2)."
    )
    res = mod.check_draft(md, PACK, None)
    assert not any("field observations" in w for w in res["warnings"])


def test_key_messages_skip_figures(mod):
    md = "## Key Messages\n\nOne.\n\nTwo.\n\n![Figure 1. x](a.png)\n\nSource: CHC\n\n## Next\n"
    assert mod.key_message_paragraphs(md) == 2


def test_html_draft_ignores_styling_and_history(mod, tmp_path):
    md = _draft("Malawi had 81 percent of average rain (Figure 1). The outlook is dry (Figure 2).")
    history = md.replace("81", "64").replace('"', "&quot;")
    page = (
        f'<!DOCTYPE html><html><head><meta name="weather_skills_history" content="{history}">'
        "<style>body { margin: 20px 40px; font-size: 14px }</style></head><body><pre>"
        + md.replace("<", "&lt;")
        + '</pre><div id="weather_skills_stamp"><span>seal 2026</span></div></body></html>'
    )
    (tmp_path / "d.html").write_text(page, encoding="utf-8")
    text = mod.read_draft(tmp_path / "d.html")
    res = mod.check_draft(text, PACK, None)
    assert res["untraceable_numbers"] == [] and res["figures_embedded"] == 2
    assert res["key_messages_paragraphs"] == 1 and "seal" not in text


def test_rendered_html_keeps_structure(mod):
    page = (
        "<html><body><h2>Key Messages</h2><p>One.</p><p>Two.</p><h2>Update</h2>"
        '<p>Malawi had 81 percent (Figure 1).</p><img alt="Figure 1. Rain" src="a.png"></body></html>'
    )
    md = mod.html_to_markdown(page)
    assert "## Key Messages" in md and "![Figure 1. Rain](a.png)" in md
    assert mod.key_message_paragraphs(md) == 2
