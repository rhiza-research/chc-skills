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
