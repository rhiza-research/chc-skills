"""Tests for plot-precip-mjo-maps on a small tropical-wave-filter-shaped Zarr (offline)."""

from __future__ import annotations

import pytest
from conftest import load_skill, make_precip_mjo_output, run_skill, write_zarr
from weather_skills_core.provenance import load_figure_history


@pytest.fixture(scope="module")
def mod():
    return load_skill("plot-precip-mjo-maps", "plot_precip_mjo_maps")


def _run(mod, tmp_path, *args, ds=None):
    inp = write_zarr(ds if ds is not None else make_precip_mjo_output(), tmp_path / "mjo.zarr")
    out = tmp_path / "maps.png"
    run_skill(mod.plot_precip_mjo_maps, "-i", str(inp), "--no-coastlines", *args, "-o", str(out))
    return out


def test_default_east_and_west(mod, tmp_path):
    out = _run(mod, tmp_path)
    assert out.stat().st_size > 0
    assert load_figure_history(out)[-1]["skill"] == "plot-precip-mjo-maps"


def test_rows_weeks_and_dateline_box(mod, tmp_path):
    out = _run(
        mod, tmp_path,
        "--rows", "raw", "--rows", "mjo", "--rows", "west",
        "--weeks", "9",  # capped at the 2 whole forecast weeks
        "--weeks-before", "2",
        "--bbox", "10/150/-10/-150",
        "--highlight-box", "none",
        "--member", "control",
    )  # fmt: skip
    assert out.stat().st_size > 0


def test_net_eastward(mod):
    ds = make_precip_mjo_output()
    east, west = ds["precip_mjo"], ds["precip_mjo_westward"]
    every = ds.longitude.values == ds.longitude.values
    # a k = 2 wave of amplitude 2 has mean square 2; west = 0.2 * east has 0.08
    assert mod._net_eastward(east, west, every) == pytest.approx(1.92, rel=1e-3)
    assert mod._net_eastward(west, east, every) < 0
    assert mod._in_lons(ds.longitude.values, 150, -150).sum() == 41


def test_first_check_version_has_no_map_field(mod, tmp_path):
    ds = make_precip_mjo_output(check="band")
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, ds=ds)
    assert exc.value.code == 2
    assert _run(mod, tmp_path, "--rows", "mjo", ds=ds).stat().st_size > 0


@pytest.mark.parametrize(
    "args",
    [
        ["--member", "7"],
        ["--bbox", "15/20/-15"],
        ["--bbox", "-15/20/15/80"],
        ["--bbox", "40/20/30/80"],
        ["--weeks-before", "9"],
        ["--weeks", "0"],
    ],
)
def test_bad_arguments(mod, tmp_path, args):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, *args)
    assert exc.value.code == 2


def _with_tight(ds):
    tight = ds["precip_mjo"].copy()
    tight.attrs.update(zonal_wavenumber="(1, 5)", period_days="(30.0, 96.0)")
    return ds.assign(precip_mjo_tight=tight)


def test_tight_row(mod, tmp_path):
    ds = _with_tight(make_precip_mjo_output())
    out = _run(mod, tmp_path, "--rows", "mjo", "--rows", "tight", ds=ds)
    assert out.stat().st_size > 0
    assert mod._tight_text(ds["precip_mjo_tight"]) == "k 1-5, 30-96 d"


def test_tight_only_input(mod, tmp_path):
    ds = _with_tight(make_precip_mjo_output()).drop_vars(["precip_mjo", "precip_mjo_westward"])
    assert _run(mod, tmp_path, ds=ds).stat().st_size > 0  # defaults to the tight row
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, "--rows", "mjo", ds=ds)
    assert exc.value.code == 2


def test_tight_row_needs_field(mod, tmp_path):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, "--rows", "tight")
    assert exc.value.code == 2


def test_daily_net_from_filter(mod, tmp_path):
    ds = make_precip_mjo_output()
    daily = (ds["precip_mjo"].isel(latitude=0, drop=True) * 0 + 3.0).rename("net")
    ds = ds.assign(mjo_check_net_eastward_daily_5s5n=daily)
    assert _run(mod, tmp_path, ds=ds).stat().st_size > 0
