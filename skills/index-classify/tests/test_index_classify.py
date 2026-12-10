"""Tests for index-classify (synthetic monthly series; no network)."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import load_skill, run_skill, write_zarr


@pytest.fixture(scope="module")
def mod():
    return load_skill("index-classify", "classify_index")


@pytest.fixture(scope="module")
def enso():
    return load_skill("enso-classify", "classify")


def _series(values, start="1981-07-01", name="siod"):
    times = pd.date_range(start, periods=len(values), freq="MS")
    ds = xr.Dataset({name: ("time", np.asarray(values, float))}, coords={"time": times})
    ds[name].attrs["units"] = "degree_Celsius"
    return ds


def _djf_series(djf_by_year, start_year=1981, other=0.0):
    """Monthly series from July start_year whose DJF months equal the given values."""
    n_years = len(djf_by_year)
    times = pd.date_range(f"{start_year}-07-01", periods=12 * n_years, freq="MS")
    vals = np.full(len(times), other)
    for k, v in enumerate(djf_by_year):
        y = start_year + k
        for t in (pd.Timestamp(y, 12, 1), pd.Timestamp(y + 1, 1, 1), pd.Timestamp(y + 1, 2, 1)):
            vals[times.get_loc(t)] = v
    return vals


def _run(mod, tmp_path, ds, *argv, capsys):
    path = tmp_path / "in.zarr"
    write_zarr(ds, path)
    run_skill(mod.index_classify, "-i", str(path), *argv)
    return capsys.readouterr()


def _json(mod, tmp_path, ds, *argv, capsys):
    return json.loads(_run(mod, tmp_path, ds, *argv, "--emit", "json", capsys=capsys).out)


@pytest.mark.parametrize(
    ("spec", "months"),
    [
        ("DJF", [12, 1, 2]),
        ("son", [9, 10, 11]),
        ("NDJFMA", [11, 12, 1, 2, 3, 4]),
        ("12,1,2", [12, 1, 2]),
    ],
)
def test_parse_season(mod, spec, months):
    assert mod.parse_season(spec) == months


def test_season_rule_grades_strength(mod, tmp_path, capsys):
    djf = [0.2, 0.7, -1.2, 1.6, -2.3, 0.0]
    rows = _json(mod, tmp_path, _series(_djf_series(djf)), capsys=capsys)
    got = [(r["label"], r["phase"], r["strength"]) for r in rows]
    assert got[:6] == [
        ("1981/82", "neutral", "none"),
        ("1982/83", "positive", "weak"),
        ("1983/84", "negative", "moderate"),
        ("1984/85", "positive", "strong"),
        ("1985/86", "negative", "very_strong"),
        ("1986/87", "neutral", "none"),
    ]


def test_season_standardization_uses_the_season_sd(mod, tmp_path, capsys):
    rng = np.random.default_rng(0)
    djf = rng.normal(0, 2.0, 45)
    rows = _json(mod, tmp_path, _series(_djf_series(djf)), "--standardize", "season", capsys=capsys)
    sd = np.std(
        [d for y, d in zip(range(1981, 2026), djf, strict=True) if 1991 <= y <= 2020], ddof=1
    )
    np.testing.assert_allclose([r["value"] for r in rows], np.round(djf / sd, 3), atol=1e-3)


def test_event_rule_and_names(mod, tmp_path, capsys):
    # A 4-month warm run Nov-Feb in 1990/91 and a 2-month cold blip in 1995/96.
    vals = _djf_series([0.0] * 20)
    times = pd.date_range("1981-07-01", periods=len(vals), freq="MS")
    for t in ("1990-11", "1990-12", "1991-01", "1991-02"):
        vals[times.get_loc(pd.Timestamp(t))] = 1.2
    for t in ("1995-12", "1996-01"):
        vals[times.get_loc(pd.Timestamp(t))] = -1.5
    ds = _series(vals)
    out = _run(
        mod,
        tmp_path,
        ds,
        "--by",
        "event",
        "--min-months",
        "3",
        "--names",
        "warm,cold",
        "--phase",
        "warm",
        "--emit",
        "years",
        capsys=capsys,
    ).out.split()
    assert out == ["1990"]
    out = _run(
        mod,
        tmp_path,
        ds,
        "--by",
        "event",
        "--min-months",
        "2",
        "--names",
        "warm,cold",
        "--phase",
        "cold",
        "--emit",
        "years",
        capsys=capsys,
    ).out.split()
    assert out == ["1995"]


def test_terciles_split_the_reference(mod, tmp_path, capsys):
    djf = np.arange(45, dtype=float) - 22
    rows = _json(mod, tmp_path, _series(_djf_series(djf)), "--by", "tercile", capsys=capsys)
    ref = [r for r in rows if 1991 <= r["year"] <= 2020]
    counts = {p: sum(r["phase"] == p for r in ref) for p in ("positive", "neutral", "negative")}
    assert counts == {"positive": 10, "neutral": 10, "negative": 10}


def test_calendar_year_season_for_the_iod(mod, tmp_path, capsys):
    times = pd.date_range("1982-01-01", periods=12 * 30, freq="MS")
    vals = np.where((times.year == 1997) & times.month.isin([9, 10, 11]), 1.8, 0.0)
    out = _run(
        mod,
        tmp_path,
        _series(vals, start="1982-01-01"),
        "--season",
        "SON",
        "--year-start-month",
        "1",
        "--phase",
        "positive",
        capsys=capsys,
    ).out
    assert "1997 " in out and "1997/98" not in out


def test_smoothing_is_centred(mod):
    months = pd.date_range("1990-01-01", periods=5, freq="MS")
    out = mod.prepare(np.array([0, 3, 0, 3, 0.0]), months, 3, "none", (1990, 1990))
    np.testing.assert_allclose(out, [np.nan, 1, 2, 1, np.nan])


def test_incomplete_last_season_is_provisional(mod, tmp_path, capsys):
    vals = _djf_series([1.0] * 10)[:-6]  # ends in January of the last year
    rows = _json(mod, tmp_path, _series(vals), "--include-provisional", capsys=capsys)
    assert rows[-1]["provisional"] is True
    rows = _json(mod, tmp_path, _series(vals), capsys=capsys)
    assert all(not r["provisional"] for r in rows)


def test_matches_enso_classify_on_roni_like_series(mod, enso, tmp_path, capsys):
    rng = np.random.default_rng(3)
    n = 12 * 50
    noise = rng.normal(0, 0.3, n)
    signal = 1.4 * np.sin(np.arange(n) * 2 * np.pi / 46)
    vals = np.convolve(signal + noise, np.ones(3) / 3, mode="same")
    ds = _series(vals, start="1960-01-01", name="roni")
    path = tmp_path / "roni.zarr"
    write_zarr(ds, path)
    run_skill(enso.enso_classify, "-i", str(path), "--emit", "json", "--include-provisional")
    want = json.loads(capsys.readouterr().out)
    run_skill(
        mod.index_classify,
        "-i",
        str(path),
        "--season-value",
        "middle",
        "--by",
        "event",
        "--min-months",
        "5",
        "--names",
        "el_nino,la_nina",
        "--emit",
        "json",
        "--include-provisional",
    )
    got = json.loads(capsys.readouterr().out)
    assert [(r["year"], r["phase"], r["strength"], r["provisional"]) for r in got] == [
        (r["year"], r["phase"], r["strength"], r["provisional"]) for r in want
    ]


@pytest.mark.parametrize(
    "argv",
    [
        ["--season", "JJ"],  # June-July crosses the July year start
        ["--standardize", "season", "--by", "event"],
        ["--strengths", "0.3"],
        ["--names", "warm"],
        ["--phase", "hot"],
    ],
)
def test_bad_options_exit(mod, tmp_path, capsys, argv):
    with pytest.raises(SystemExit) as exc:
        _run(mod, tmp_path, _series(_djf_series([0.0] * 30)), *argv, capsys=capsys)
    assert exc.value.code == 2
