# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "cftime",
#   "numpy",
#   "pandas",
#   "xarray",
# ]
# ///
"""Classify the years of a monthly climate index (SIOD, ENSO, IOD) as positive, negative or neutral, graded by strength."""

from __future__ import annotations

import json
import math
import re
import sys
from itertools import pairwise
from typing import NamedTuple

from weather_skills_core import Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

# One row per index year (12 months from --year-start-month, labelled by the year it starts).
# A year's phase comes from its peak --season:
#   season  the season value (mean, or middle month, of the index over the season) beyond
#           +/- --threshold; strength from |value|.
#   event   runs of at least --min-months consecutive months beyond +/- --threshold; a year
#           takes the run covering its season's middle month, strength from the run's peak
#           (the NOAA ENSO rule with --min-months 5 on RONI).
#   tercile the season value against the reference years' terciles; no strength.
# --standardize divides the index by a reference SD first (indices are anomalies already).

STRENGTHS = ("none", "weak", "moderate", "strong", "very_strong")
MONTHS = "JFMAMJJASOND"
_EPS = 1e-9


class Run(NamedTuple):
    sign: int
    first: int
    last: int
    peak: float
    ongoing: bool


class Row(NamedTuple):
    year: int
    phase: int
    strength: int
    value: float
    peak: float
    run_start: str
    run_end: str
    provisional: bool


# ----------------------------------------------------------------------------- parsing


def parse_season(spec: str) -> list[int]:
    """'DJF', 'NDJFMA', 'SON' or '12,1,2' -> calendar months in order."""
    spec = spec.strip().upper()
    if re.fullmatch(r"\d{1,2}(,\d{1,2})*", spec):
        months = [int(m) for m in spec.split(",")]
        if any(m < 1 or m > 12 for m in months):
            raise UsageError(f"--season months must be 1-12; got {spec!r}.")
        for a, b in pairwise(months):
            if b != a % 12 + 1:
                raise UsageError(f"--season months must be consecutive; got {spec!r}.")
        return months
    if len(spec) < 2 or len(spec) > 12 or not spec.isalpha():
        raise UsageError(
            f"--season takes month initials (DJF, SON, NDJFMA) or numbers (12,1,2); got {spec!r}."
        )
    start = (MONTHS * 2).find(spec)
    if start < 0:
        raise UsageError(f"--season {spec!r} is not a run of consecutive month initials.")
    return [(start + k) % 12 + 1 for k in range(len(spec))]


def parse_floors(spec: str) -> tuple[float, ...]:
    """'1.0,1.5,2.0' -> floors of moderate, strong, very_strong (fewer is fine)."""
    if not spec.strip():
        return ()
    try:
        floors = tuple(float(x) for x in spec.split(","))
    except ValueError:
        raise UsageError(f"--strengths takes numbers like 1.0,1.5,2.0; got {spec!r}.") from None
    if len(floors) > 3 or list(floors) != sorted(floors):
        raise UsageError("--strengths takes up to three increasing values.")
    return floors


def parse_years(spec: str | None, flag: str):
    if not spec:
        return None
    try:
        a, b = spec.split("-", 1) if "-" in spec else (spec, spec)
        lo, hi = int(a), int(b)
    except ValueError:
        raise UsageError(f"{flag} takes YYYY or YYYY-YYYY; got {spec!r}.") from None
    if lo > hi:
        raise UsageError(f"{flag} {spec}: the first year is after the last.")
    return lo, hi


# ----------------------------------------------------------------------------- core


def strength_of(value: float, threshold: float, floors) -> int:
    """0 none, 1 weak, 2 moderate... for an absolute value."""
    if math.isnan(value) or value < threshold - _EPS:
        return 0
    return 1 + sum(value >= f - _EPS for f in floors)


def find_runs(values, threshold: float, min_months: int) -> list[Run]:
    """Runs of consecutive values at or beyond +/-threshold; NaN ends a run.

    A run reaching the end of the series is kept even when short: it may yet qualify.
    """
    import numpy as np

    runs, n, k = [], len(values), 0
    while k < n:
        v = values[k]
        sign = 1 if v >= threshold - _EPS else -1 if v <= -threshold + _EPS else 0
        if sign == 0 or np.isnan(v):
            k += 1
            continue
        j = k
        while j + 1 < n and sign * values[j + 1] >= threshold - _EPS:
            j += 1
        ongoing = j == n - 1
        if j - k + 1 >= min_months or ongoing:
            runs.append(Run(sign, k, j, float(np.nanmax(np.abs(values[k : j + 1]))), ongoing))
        k = j + 1
    return runs


def season_positions(months, year: int, start_month: int, season: list[int]):
    """Indices into ``months`` of the season in index year ``year`` (None where absent)."""
    import pandas as pd

    out = []
    for m in season:
        y = year if m >= start_month else year + 1
        t = pd.Timestamp(y, m, 1)
        hit = months.get_indexer([t])[0]
        out.append(None if hit < 0 else int(hit))
    return out


def classify(
    months,
    values,
    *,
    season,
    start_month,
    by,
    threshold,
    floors,
    min_months,
    season_value,
    season_scale,
    reference,
):
    """One Row per index year that has any month in the series."""
    import numpy as np
    import pandas as pd

    months = pd.DatetimeIndex(months)
    year_of = np.where(months.month >= start_month, months.year, months.year - 1)
    years = range(int(year_of.min()), int(year_of.max()) + 1)

    # Season value per year.
    raw = {}
    for y in years:
        pos = season_positions(months, y, start_month, season)
        vals = [values[p] if p is not None else np.nan for p in pos]
        if season_value == "middle":
            raw[y] = vals[len(vals) // 2]
        else:
            raw[y] = float(np.mean(vals)) if all(np.isfinite(vals)) else np.nan
    ref_vals = np.array(
        [raw[y] for y in years if reference[0] <= y <= reference[1] and np.isfinite(raw[y])]
    )
    scale = 1.0
    if season_scale:
        if len(ref_vals) < 10:
            raise UsageError(
                f"--standardize season needs at least 10 reference years with the full season; "
                f"{len(ref_vals)} in {reference[0]}-{reference[1]}."
            )
        scale = float(np.std(ref_vals, ddof=1))
        ref_vals = ref_vals / scale
    season_val = {y: raw[y] / scale for y in years}

    runs = find_runs(values, threshold, min_months) if by == "event" else []
    if by == "tercile":
        if len(ref_vals) < 9:
            raise UsageError(
                f"--by tercile needs at least 9 reference years with the full season; "
                f"{len(ref_vals)} in {reference[0]}-{reference[1]}."
            )
        lo, hi = np.quantile(ref_vals, [1 / 3, 2 / 3])

    last_time = months[-1]
    rows = []
    for y in years:
        v = season_val[y]
        pos = season_positions(months, y, start_month, season)
        middle = pos[len(pos) // 2]
        season_end = pd.Timestamp(y if season[-1] >= start_month else y + 1, season[-1], 1)
        provisional = not np.isfinite(v) or last_time < season_end
        phase, strength, peak, r0, r1 = 0, 0, float("nan"), "", ""
        if by == "season":
            if np.isfinite(v):
                phase = 1 if v >= threshold - _EPS else -1 if v <= -threshold + _EPS else 0
                strength = strength_of(abs(v), threshold, floors) if phase else 0
        elif by == "tercile":
            if np.isfinite(v):
                phase = 1 if v > hi else -1 if v < lo else 0
        else:
            run = None
            if middle is not None:
                run = next((r for r in runs if r.first <= middle <= r.last), None)
            elif last_time < pd.Timestamp(
                y if season[len(season) // 2] >= start_month else y + 1,
                season[len(season) // 2],
                1,
            ):
                # Season not reached yet: a run still going at the end of the record in this
                # year gives a provisional phase.
                run = next((r for r in runs if r.ongoing and year_of[r.last] == y), None)
            if run is not None:
                if run.ongoing or run.last - run.first + 1 < min_months:
                    provisional = True
                phase = run.sign
                strength = strength_of(run.peak, threshold, floors)
                peak = run.peak * run.sign
                r0, r1 = months[run.first].strftime("%Y-%m"), months[run.last].strftime("%Y-%m")
        rows.append(Row(y, phase, strength, v, peak, r0, r1, provisional))
    return rows


def _series(ds, variable):
    import numpy as np
    import pandas as pd

    candidates = [v for v in ds.data_vars if ds[v].dims == ("time",)]
    if variable:
        if variable not in ds.data_vars or ds[variable].dims != ("time",):
            raise UsageError(
                f"--variable {variable!r} is not a time series in the input; "
                f"time series: {candidates or 'none'}."
            )
        name = variable
    elif len(candidates) == 1:
        name = candidates[0]
    else:
        raise UsageError(f"pick the index with --variable; time series in the input: {candidates}.")
    da = ds[name].sortby("time")
    if hasattr(da, "pint") and getattr(da.pint, "units", None) is not None:
        da = da.pint.dequantify()
    times = pd.DatetimeIndex(da["time"].values)
    if len(times) < 24:
        raise UsageError("the index needs at least two years of monthly values.")
    step = np.median(np.diff(times.values).astype("timedelta64[D]").astype(int))
    if np.any(np.diff(times.year * 12 + times.month) < 1) or step > 31:
        raise UsageError(
            f"{name!r} is not monthly; make it monthly first (aggregate-temporal --period monthly)."
        )
    full = pd.date_range(times[0].replace(day=1), times[-1].replace(day=1), freq="MS")
    by_month = pd.Series(da.values.astype(float), index=times.to_period("M").to_timestamp())
    return name, full, by_month.reindex(full).to_numpy(), da.attrs.get("units", "")


def prepare(values, months, smooth, standardize, reference):
    """Optional centred running mean, then division by a reference SD."""
    import pandas as pd

    s = pd.Series(values, index=months)
    if smooth > 1:
        s = s.rolling(smooth, center=True, min_periods=smooth).mean()
    in_ref = (months.year >= reference[0]) & (months.year <= reference[1])
    if standardize == "all":
        ref = s[in_ref].dropna()
        if len(ref) < 24:
            raise UsageError(f"--reference {reference[0]}-{reference[1]} has too few values.")
        s = s / ref.std(ddof=1)
    elif standardize == "month":
        ref = s[in_ref]
        sd = ref.groupby(ref.index.month).std(ddof=1)
        if sd.isna().any() or len(sd) < 12:
            raise UsageError(f"--reference {reference[0]}-{reference[1]} lacks some months.")
        s = s / sd.reindex(s.index.month).to_numpy()
    return s.to_numpy(dtype="float64")


# ----------------------------------------------------------------------------- output


def _label(year: int, start_month: int) -> str:
    return str(year) if start_month == 1 else f"{year}/{(year + 1) % 100:02d}"


@weather_skill(name="index-classify", version=_SKILL_VERSION, output=False)
@weather_skill.argument(
    "-i",
    "--input",
    type=Dataset("any"),
    required=True,
    help="Monthly index Zarr (siod-index, iod-enso-fetch --index roni, iod-mode-index...).",
)
@weather_skill.argument("--variable", "-v", help="Index variable. Default: the only time series.")
@weather_skill.argument(
    "--season", default="DJF", help="Peak season: month initials or numbers. Default: DJF."
)
@weather_skill.argument(
    "--year-start-month",
    type=int,
    default=7,
    help="First month of an index year (7: July-June, labelled 1997/98). Default: 7.",
)
@weather_skill.argument(
    "--by",
    choices=["season", "event", "tercile"],
    default="season",
    help="Phase from the season value, a persistent run, or reference terciles. Default: season.",
)
@weather_skill.argument(
    "--season-value",
    choices=["mean", "middle"],
    default="mean",
    help="Season value: mean of its months, or its middle month (for 3-month running "
    "indices such as RONI). Default: mean.",
)
@weather_skill.argument(
    "--standardize",
    choices=["none", "all", "month", "season"],
    default="none",
    help="Divide by a reference SD: none, all months, each calendar month, or the season "
    "values (not with --by event). Default: none.",
)
@weather_skill.argument(
    "--reference",
    default="1991-2020",
    help="Years for SDs and terciles, YYYY-YYYY. Default: 1991-2020.",
)
@weather_skill.argument(
    "--smooth",
    type=int,
    default=1,
    help="Centred running mean over this many months first. Default: 1 (none).",
)
@weather_skill.argument(
    "--threshold", type=float, default=0.5, help="Phase threshold. Default: 0.5."
)
@weather_skill.argument(
    "--strengths",
    default="1.0,1.5,2.0",
    help="Floors of moderate, strong, very_strong. Default: 1.0,1.5,2.0.",
)
@weather_skill.argument(
    "--min-months",
    type=int,
    default=3,
    help="With --by event: months in a row beyond the threshold. Default: 3.",
)
@weather_skill.argument(
    "--names",
    default="positive,negative",
    help="Names of the positive and negative phase, e.g. el_nino,la_nina. Default: "
    "positive,negative.",
)
@weather_skill.argument("--phase", help="Keep only years of this phase name or neutral.")
@weather_skill.argument(
    "--min-strength",
    choices=["weak", "moderate", "strong", "very_strong"],
    default="weak",
    help="With --phase: weakest strength kept. Default: weak.",
)
@weather_skill.argument("--years", help="Keep index years YYYY or YYYY-YYYY. Default: all.")
@weather_skill.argument(
    "--include-provisional",
    action="store_true",
    help="Also keep years whose season is not complete or whose run is still going.",
)
@weather_skill.argument(
    "--emit",
    choices=["table", "years", "json"],
    default="table",
    help="stdout: table (default), years (space-separated) or json.",
)
def index_classify(
    ds,
    variable,
    season,
    year_start_month,
    by,
    season_value,
    standardize,
    reference,
    smooth,
    threshold,
    strengths,
    min_months,
    names,
    phase,
    min_strength,
    years,
    include_provisional,
    emit,
    **kwargs,
):
    """Classify the years of a monthly climate index (SIOD, ENSO, IOD) as positive, negative or neutral, graded by strength."""
    if not 1 <= year_start_month <= 12:
        raise UsageError("--year-start-month must be 1-12.")
    if threshold <= 0:
        raise UsageError("--threshold must be > 0.")
    if smooth < 1 or min_months < 1:
        raise UsageError("--smooth and --min-months must be >= 1.")
    if standardize == "season" and by == "event":
        raise UsageError("--standardize season needs --by season or tercile; use month for events.")
    months_in = parse_season(season)
    if len(months_in) > 12:
        raise UsageError("--season is longer than a year.")
    # The season must sit inside one index year.
    offs = [(m - year_start_month) % 12 for m in months_in]
    if offs != sorted(offs):
        raise UsageError(
            f"--season {season} crosses the start of the index year (month {year_start_month}); "
            "change --year-start-month."
        )
    floors = parse_floors(strengths)
    if floors and floors[0] <= threshold:
        raise UsageError("--strengths must all be above --threshold.")
    ref = parse_years(reference, "--reference")
    pos_name, neg_name = (n.strip() for n in (names.split(",") + [""])[:2])
    if not pos_name or not neg_name or pos_name == neg_name or "neutral" in (pos_name, neg_name):
        raise UsageError("--names takes two different names, e.g. el_nino,la_nina.")
    phase_names = {1: pos_name, -1: neg_name, 0: "neutral"}
    want = None
    if phase:
        lookup = {v: k for k, v in phase_names.items()}
        lookup.update({"positive": 1, "negative": -1})
        if phase not in lookup:
            raise UsageError(f"--phase takes {pos_name}, {neg_name} or neutral; got {phase!r}.")
        want = lookup[phase]

    name, months, values, units = _series(ds, variable)
    values = prepare(values, months, smooth, standardize, ref)
    rows = classify(
        months,
        values,
        season=months_in,
        start_month=year_start_month,
        by=by,
        threshold=threshold,
        floors=floors,
        min_months=min_months,
        season_value=season_value,
        season_scale=standardize == "season",
        reference=ref,
    )
    keep_years = parse_years(years, "--years")
    floor = STRENGTHS.index(min_strength)
    chosen = []
    for r in rows:
        if keep_years and not keep_years[0] <= r.year <= keep_years[1]:
            continue
        if r.provisional and not include_provisional:
            continue
        if want is not None:
            if r.phase != want:
                continue
            if want != 0 and by != "tercile" and r.strength < floor:
                continue
        chosen.append(r)

    unit = "SD" if standardize != "none" else (units or "index units")
    print(
        f"{name}: {months[0]:%Y-%m}..{months[-1]:%Y-%m}, season {season.upper()} "
        f"({season_value}), by {by}, threshold {threshold:g} {unit}, "
        f"{len(rows)} years, {len(chosen)} kept",
        file=sys.stderr,
    )
    if emit == "years":
        print(" ".join(str(r.year) for r in chosen))
        return
    if emit == "json":

        def num(x):
            return None if math.isnan(x) else round(x, 3)

        print(
            json.dumps(
                [
                    {
                        "year": r.year,
                        "label": _label(r.year, year_start_month),
                        "phase": phase_names[r.phase],
                        "strength": STRENGTHS[r.strength] if by != "tercile" else None,
                        "value": num(r.value),
                        "peak": num(r.peak),
                        "run": [r.run_start, r.run_end] if r.run_start else None,
                        "provisional": r.provisional,
                    }
                    for r in chosen
                ]
            )
        )
        return
    width = max(9, len(pos_name) + 2, len(neg_name) + 2)
    print(f"{'year':<9}{'phase':<{width}}{'strength':<13}{'value':>7}{'peak':>7}  run")
    for r in chosen:
        v = "" if math.isnan(r.value) else f"{r.value:+.2f}"
        p = "" if math.isnan(r.peak) else f"{r.peak:+.2f}"
        run = f"{r.run_start}..{r.run_end}" if r.run_start else ""
        note = " (provisional)" if r.provisional else ""
        strength = STRENGTHS[r.strength] if by != "tercile" else ""
        print(
            f"{_label(r.year, year_start_month):<9}{phase_names[r.phase]:<{width}}"
            f"{strength:<13}{v:>7}{p:>7}  {run}{note}"
        )


if __name__ == "__main__":
    index_classify()
