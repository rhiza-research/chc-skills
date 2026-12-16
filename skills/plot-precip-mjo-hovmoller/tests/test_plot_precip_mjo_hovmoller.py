"""Tests for plot-precip-mjo-hovmoller on a small tropical-wave-filter-shaped Zarr."""

from __future__ import annotations

import pytest
from conftest import load_skill, make_precip_mjo_output, run_skill, write_zarr
from weather_skills_core.provenance import load_figure_history


@pytest.fixture(scope="module")
def mod():
    return load_skill("plot-precip-mjo-hovmoller", "plot_precip_mjo_hovmoller")


def test_renders_all_panels(mod, tmp_path):
    inp = write_zarr(make_precip_mjo_output(), tmp_path / "mjo.zarr")
    out = tmp_path / "hov.png"
    run_skill(mod.plot_precip_mjo_hovmoller, "-i", str(inp), "-o", str(out))
    assert out.stat().st_size > 0
    assert load_figure_history(out)[-1]["skill"] == "plot-precip-mjo-hovmoller"


def test_member_panels_and_window(mod, tmp_path):
    inp = write_zarr(make_precip_mjo_output(), tmp_path / "mjo.zarr")
    out = tmp_path / "m.png"
    run_skill(
        mod.plot_precip_mjo_hovmoller,
        "-i", str(inp),
        "--member", "control",
        "--panels", "raw",
        "--panels", "west",
        "--smooth-days", "1",
        "--weeks-before", "2",
        "--weeks-after", "1",
        "--highlight-lon", "none",
        "-o", str(out),
    )  # fmt: skip
    assert out.stat().st_size > 0


def test_first_check_version(mod, tmp_path):
    """Outputs whose westward field is only the 5S-5N mean still draw every panel."""
    inp = write_zarr(make_precip_mjo_output(check="band"), tmp_path / "band.zarr")
    out = tmp_path / "band.png"
    run_skill(mod.plot_precip_mjo_hovmoller, "-i", str(inp), "-o", str(out))
    assert out.stat().st_size > 0


def test_old_output_without_check(mod, tmp_path):
    """Without the MJO check the default panels are those the input holds; asking for a
    check panel is a usage error."""
    inp = write_zarr(make_precip_mjo_output(check=None), tmp_path / "old.zarr")
    out = tmp_path / "old.png"
    run_skill(mod.plot_precip_mjo_hovmoller, "-i", str(inp), "-o", str(out))
    assert out.stat().st_size > 0
    with pytest.raises(SystemExit) as exc:
        run_skill(
            mod.plot_precip_mjo_hovmoller, "-i", str(inp), "--panels", "net",
            "-o", str(tmp_path / "x.png"),
        )  # fmt: skip
    assert exc.value.code == 2


def test_check_text(mod):
    ds = make_precip_mjo_output()
    lines = mod._check_text(ds, {"Kenya": (33, 42)})
    for width in (60, 120, 1000):
        note = mod._wrap_check(lines, width)
        text = "\n".join(note)
        assert note[0].startswith("MJO check, Kenya 33-42E:")
        assert "net eastward +1.50 obs / +1.20 fc (+3.00 clim)" in text
        assert "propagating share +0.40 obs" in text and "k=0 share" in text
        # every line fits, except a single part that is longer than the width on its own
        assert all(len(ln) <= max(width, 60) for ln in note)
    assert len(mod._wrap_check(lines, 1000)) == 1
    assert mod._check_text(make_precip_mjo_output(check="band"), {"Kenya": (33, 42)}) == []


def test_all_five_panels(mod, tmp_path):
    inp = write_zarr(make_precip_mjo_output(), tmp_path / "mjo.zarr")
    out = tmp_path / "five.png"
    args = [a for p in mod.PANELS for a in ("--panels", p)]
    run_skill(mod.plot_precip_mjo_hovmoller, "-i", str(inp), *args, "-o", str(out))
    assert out.stat().st_size > 0


@pytest.mark.parametrize(
    "args", [["--member", "7"], ["--member", "best"], ["--highlight-lon", "33-42"]]
)
def test_bad_arguments(mod, tmp_path, args):
    inp = write_zarr(make_precip_mjo_output(), tmp_path / "mjo.zarr")
    with pytest.raises(SystemExit) as exc:
        run_skill(
            mod.plot_precip_mjo_hovmoller, "-i", str(inp), *args, "-o", str(tmp_path / "x.png")
        )
    assert exc.value.code == 2


def test_not_filter_output(mod, tmp_path):
    ds = make_precip_mjo_output().drop_vars("precip_mjo")
    inp = write_zarr(ds, tmp_path / "other.zarr")
    with pytest.raises(SystemExit) as exc:
        run_skill(mod.plot_precip_mjo_hovmoller, "-i", str(inp), "-o", str(tmp_path / "x.png"))
    assert exc.value.code == 2
