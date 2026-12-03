"""Tests for plot-precip-mjo-hovmoller on a small precip-mjo-filter-shaped Zarr."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, run_skill, write_zarr
from weather_skills_core.provenance import load_figure_history


@pytest.fixture(scope="module")
def mod():
    return load_skill("plot-precip-mjo-hovmoller", "plot_precip_mjo_hovmoller")


def _output(check=True, members=3, before=40, after=20):
    """A precip-mjo-filter-shaped dataset: 15S-15N, 1.5 degrees, IMERG days then forecast."""
    rng = np.random.default_rng(0)
    lats = np.arange(-15.0, 15.01, 1.5)
    lons = np.arange(-180.0, 180.0, 1.5)
    first = pd.Timestamp("2026-11-30")
    times = pd.date_range(first - pd.Timedelta(days=before), periods=before + after, freq="D")
    t = np.arange(len(times))[:, None]
    wave = 2 * np.cos(np.deg2rad(lons)[None, :] * 2 - 2 * np.pi * t / 40)
    full = ("number", "time", "latitude", "longitude")
    shape = (members, len(times), len(lats), len(lons))
    noise = rng.normal(0, 3, shape)
    mjo = np.broadcast_to(wave[None, :, None, :], shape)
    data = {
        "precip_anomaly": (full, (noise + mjo).astype("float32"), {"units": "mm day-1"}),
        "precip_mjo": (
            full,
            mjo.astype("float32"),
            {"units": "mm day-1", "zonal_wavenumber": "(0, 9)", "period_days": "(20, 100)"},
        ),
    }
    attrs = {"forecast_reference_time": "2026-11-30", "first_forecast_day": "2026-11-30"}
    coords = {
        "number": np.arange(members),
        "time": times,
        "latitude": lats,
        "longitude": lons,
        "is_forecast": ("time", np.asarray(times >= first)),
    }
    if check:
        band = ("number", "time", "longitude")
        data["precip_mjo_tight_5s5n"] = (band, 0.7 * mjo[:, :, 0], {"units": "mm day-1"})
        data["precip_mjo_westward_5s5n"] = (
            band,
            0.2 * mjo[:, :, 0, ::-1],
            {"units": "mm day-1", "long_name": "... filtered to westward k 1-9, 20-100 days"},
        )
        for name, v in (
            ("mjo_check_east_west_ratio", (1.5, 1.2, 3.0)),
            ("mjo_check_tight_ratio", (0.5, np.nan, 0.7)),
            ("mjo_check_k0_share", (0.2, 0.1, 0.05)),
        ):
            data[name] = (
                ("check_window", "longitude"),
                np.repeat(np.array(v, "float32")[:, None], len(lons), axis=1),
                {"units": "1"},
            )
        coords["check_window"] = ["observed", "forecast", "climate"]
        attrs["tight_band"] = "eastward k 1-5, 30-96 days"
    ds = xr.Dataset(data, coords=coords, attrs=attrs)
    ds["latitude"].attrs.update(standard_name="latitude", units="degrees_north")
    ds["longitude"].attrs.update(standard_name="longitude", units="degrees_east")
    return ds


def test_renders_all_panels(mod, tmp_path):
    inp = write_zarr(_output(), tmp_path / "mjo.zarr")
    out = tmp_path / "hov.png"
    run_skill(mod.plot_precip_mjo_hovmoller, "-i", str(inp), "-o", str(out))
    assert out.stat().st_size > 0
    assert load_figure_history(out)[-1]["skill"] == "plot-precip-mjo-hovmoller"


def test_member_panels_and_window(mod, tmp_path):
    inp = write_zarr(_output(), tmp_path / "mjo.zarr")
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


def test_old_output_without_check(mod, tmp_path):
    inp = write_zarr(_output(check=False), tmp_path / "old.zarr")
    out = tmp_path / "old.png"
    run_skill(
        mod.plot_precip_mjo_hovmoller, "-i", str(inp), "--panels", "raw", "--panels", "mjo",
        "-o", str(out),
    )  # fmt: skip
    assert out.stat().st_size > 0
    with pytest.raises(SystemExit) as exc:
        run_skill(mod.plot_precip_mjo_hovmoller, "-i", str(inp), "-o", str(tmp_path / "x.png"))
    assert exc.value.code == 2


@pytest.mark.parametrize(
    "args", [["--member", "7"], ["--member", "best"], ["--highlight-lon", "33-42"]]
)
def test_bad_arguments(mod, tmp_path, args):
    inp = write_zarr(_output(), tmp_path / "mjo.zarr")
    with pytest.raises(SystemExit) as exc:
        run_skill(
            mod.plot_precip_mjo_hovmoller, "-i", str(inp), *args, "-o", str(tmp_path / "x.png")
        )
    assert exc.value.code == 2


def test_not_filter_output(mod, tmp_path):
    ds = _output().drop_vars("precip_mjo")
    inp = write_zarr(ds, tmp_path / "other.zarr")
    with pytest.raises(SystemExit) as exc:
        run_skill(mod.plot_precip_mjo_hovmoller, "-i", str(inp), "-o", str(tmp_path / "x.png"))
    assert exc.value.code == 2
