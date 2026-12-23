"""figure-panels: grid layout of PNGs."""

from __future__ import annotations

import pytest
from conftest import load_skill, run_skill
from PIL import Image


@pytest.fixture
def mod():
    return load_skill("figure-panels", "panels")


def _img(path, w, h):
    Image.new("RGB", (w, h), "red").save(path)
    return path


def test_two_by_two(mod, tmp_path):
    ins = [_img(tmp_path / f"{i}.png", 200, 100 + 50 * i) for i in range(4)]
    out = tmp_path / "p.png"
    run_skill(
        mod.panels,
        *[a for i, p in enumerate(ins) for a in ("-i", f"{p}=Panel {i}")],
        "--cols",
        "2",
        "--panel-width",
        "300",
        "--title",
        "T",
        "-o",
        str(out),
    )
    im = Image.open(out)
    assert im.width == 2 * 300 + 3 * 10
    assert im.height > 150 + 300  # two rows, the tallest image per row scaled to 300 wide


def test_needs_two_images(mod, tmp_path):
    with pytest.raises(SystemExit):
        run_skill(
            mod.panels, "-i", str(_img(tmp_path / "a.png", 10, 10)), "-o", str(tmp_path / "o.png")
        )
