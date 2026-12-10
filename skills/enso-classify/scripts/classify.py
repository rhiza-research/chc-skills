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
"""Classify ENSO years as El Niño, La Niña or neutral, graded by strength, from a RONI Zarr."""

from __future__ import annotations

import json
import sys
from typing import NamedTuple

from weather_skills_core import Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

# Source -> output:
#   input  RONI (iod-enso-fetch --index roni): 3-month running means, time = middle month.
#   output one row per ENSO year Y (July Y to June Y+1, so DJF Y/Y+1 is in it), labelled by
#          the year the event develops (1997 = the 1997/98 El Niño).
# Rule (NOAA CPC, Magadzire et al. 2026): an event is a run of at least --min-seasons
# consecutive overlapping seasons at or beyond +/- --threshold. A year takes the phase of the
# event that covers its DJF season and the strength of that event's peak.

STRENGTHS = ("none", "weak", "moderate", "strong", "very_strong")
STRENGTH_FLOORS = (1.0, 1.5, 2.0)  # peak |index| from which moderate, strong, very_strong start
PHASES = {"la_nina": -1, "neutral": 0, "el_nino": 1}
_EPS = 1e-9


class Event(NamedTuple):
    sign: int  # +1 warm, -1 cold
    first: int  # index of the first season in the series
    last: int  # index of the last season
    peak: float  # largest |value| in the run
    ongoing: bool  # the run reaches the end of the series


class Row(NamedTuple):
    year: int
    phase: int
    strength: int
    peak: float
    djf: float
    djf_phase: int
    provisional: bool
    event_start: str
    event_end: str


def strength_of(peak: float) -> int:
    """1 weak, 2 moderate, 3 strong, 4 very strong for an event's peak |index|."""
    return 1 + sum(peak >= f - _EPS for f in STRENGTH_FLOORS)


def find_events(values, threshold: float, min_seasons: int) -> list[Event]:
    """Runs of consecutive values at or beyond +/-threshold; NaN ends a run.

    A run reaching the end of the series is kept even when still short: it may yet qualify.
    """
    import numpy as np

    events = []
    n = len(values)
    k = 0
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
        if j - k + 1 >= min_seasons or ongoing:
            peak = float(np.nanmax(np.abs(values[k : j + 1])))
            events.append(Event(sign, k, j, peak, ongoing))
        k = j + 1
    return events


def classify(times, values, threshold: float, min_seasons: int) -> list[Row]:
    """One Row per ENSO year whose DJF season, or any season, is in the series."""
    import numpy as np
    import pandas as pd

    months = pd.DatetimeIndex(times)
    events = find_events(values, threshold, min_seasons)
    last_time = months[-1]
    # ENSO year of each season: July Y .. June Y+1 belong to Y.
    enso_year = np.where(months.month >= 7, months.year, months.year - 1)
    rows = []
    for year in range(int(enso_year.min()), int(enso_year.max()) + 1):
        djf_time = pd.Timestamp(year + 1, 1, 1)
        hit = np.nonzero((months.year == djf_time.year) & (months.month == 1))[0]
        djf_idx = int(hit[0]) if hit.size else None
        djf = float(values[djf_idx]) if djf_idx is not None else float("nan")
        djf_phase = 0
        if np.isfinite(djf):
            djf_phase = 1 if djf >= threshold - _EPS else -1 if djf <= -threshold + _EPS else 0

        event = None
        provisional = djf_idx is None
        if djf_idx is not None:
            event = next((e for e in events if e.first <= djf_idx <= e.last), None)
        elif last_time < djf_time:
            # DJF not observed yet: an event running at the end of the series in this year
            # gives a provisional phase.
            event = next((e for e in events if e.ongoing and enso_year[e.last] == year), None)
        if event is not None and event.ongoing:
            provisional = True
        if event is not None and event.last - event.first + 1 < min_seasons:
            # Still too short to be an event, but running: provisional.
            provisional = True
        phase = event.sign if event is not None else 0
        strength = strength_of(event.peak) if event is not None else 0
        rows.append(
            Row(
                year=year,
                phase=phase,
                strength=strength,
                peak=event.peak * event.sign if event is not None else float("nan"),
                djf=djf,
                djf_phase=djf_phase,
                provisional=provisional,
                event_start=months[event.first].strftime("%Y-%m") if event is not None else "",
                event_end=months[event.last].strftime("%Y-%m") if event is not None else "",
            )
        )
    return rows


def _series(ds, variable):
    import numpy as np
    import pandas as pd

    if isinstance(variable, str):
        variable = [variable]
    candidates = [v for v in ds.data_vars if ds[v].dims == ("time",)]
    if variable:
        if len(variable) > 1:
            raise UsageError("pass one --variable.")
        name = variable[0]
        if name not in ds.data_vars or ds[name].dims != ("time",):
            raise UsageError(
                f"--variable {name!r} is not a time series in the input; "
                f"time series: {candidates or 'none'}."
            )
    elif "roni" in ds.data_vars:
        name = "roni"
    elif len(candidates) == 1:
        name = candidates[0]
    else:
        raise UsageError(f"pick the index with --variable; time series in the input: {candidates}.")

    da = ds[name].sortby("time")
    if hasattr(da, "pint") and getattr(da.pint, "units", None) is not None:
        da = da.pint.dequantify()
    times = pd.DatetimeIndex(da["time"].values)
    if len(times) < 2:
        raise UsageError("the index needs at least two time steps.")
    gaps = np.diff(times.year * 12 + times.month)
    if (
        np.any(gaps < 1)
        or np.median(np.diff(times.values).astype("timedelta64[D]").astype(int)) > 31
    ):
        raise UsageError(
            f"{name!r} is not monthly: enso-classify needs a monthly series of overlapping "
            "3-month seasons (RONI from iod-enso-fetch --index roni)."
        )
    # Put missing months back as NaN so they break runs.
    full = pd.date_range(times[0].replace(day=1), times[-1].replace(day=1), freq="MS")
    by_month = pd.Series(da.values.astype(float), index=times.to_period("M").to_timestamp())
    values = by_month.reindex(full).to_numpy()
    return name, full, values


def _parse_years(spec: str | None) -> tuple[int, int] | None:
    if not spec:
        return None
    try:
        if "-" in spec:
            a, b = spec.split("-", 1)
            lo, hi = int(a), int(b)
        else:
            lo = hi = int(spec)
    except ValueError:
        raise UsageError(f"--years takes YYYY or YYYY-YYYY; got {spec!r}.") from None
    if lo > hi:
        raise UsageError(f"--years {spec}: the first year is after the last.")
    return lo, hi


def select(rows, phase, min_strength, by, years, include_provisional):
    lo_hi = _parse_years(years)
    floor = STRENGTHS.index(min_strength)
    out = []
    for r in rows:
        if lo_hi and not (lo_hi[0] <= r.year <= lo_hi[1]):
            continue
        if r.provisional and not include_provisional:
            continue
        if phase is not None:
            got = r.djf_phase if by == "djf" else r.phase
            if got != PHASES[phase]:
                continue
            if phase != "neutral" and by == "event" and r.strength < floor:
                continue
            if phase != "neutral" and by == "djf" and abs(r.djf) < _strength_floor(floor):
                continue
        out.append(r)
    return out


def _strength_floor(level: int) -> float:
    """Smallest |value| of a strength level (1 weak = 0.5 is handled by the phase test)."""
    return 0.0 if level <= 1 else STRENGTH_FLOORS[level - 2]


def _label(year: int) -> str:
    return f"{year}/{(year + 1) % 100:02d}"


def _phase_name(p: int) -> str:
    return {1: "el_nino", -1: "la_nina", 0: "neutral"}[p]


def _print_table(rows) -> None:
    print(f"{'year':<9}{'phase':<9}{'strength':<13}{'peak':>6}{'DJF':>7}  {'DJF phase':<10}event")
    for r in rows:
        peak = f"{r.peak:+.2f}" if r.peak == r.peak else ""
        djf = f"{r.djf:+.2f}" if r.djf == r.djf else ""
        event = f"{r.event_start}..{r.event_end}" if r.event_start else ""
        note = " (provisional)" if r.provisional else ""
        print(
            f"{_label(r.year):<9}{_phase_name(r.phase):<9}{STRENGTHS[r.strength]:<13}"
            f"{peak:>6}{djf:>7}  {_phase_name(r.djf_phase):<10}{event}{note}"
        )


@weather_skill(name="enso-classify", version=_SKILL_VERSION, output=False)
@weather_skill.argument(
    "-i",
    "--input",
    type=Dataset("any"),
    required=True,
    help="RONI Zarr from iod-enso-fetch --index roni.",
)
@weather_skill.argument("--variable", "-v", help="Index variable. Default: roni.")
@weather_skill.argument(
    "--threshold", type=float, default=0.5, help="Event threshold in degC. Default: 0.5."
)
@weather_skill.argument(
    "--min-seasons",
    type=int,
    default=5,
    help="Consecutive seasons at or beyond the threshold. Default: 5.",
)
@weather_skill.argument(
    "--phase",
    choices=list(PHASES),
    help="Keep only years of this phase: el_nino, la_nina or neutral. Default: all years.",
)
@weather_skill.argument(
    "--min-strength",
    choices=list(STRENGTHS[1:]),
    default="weak",
    help="With --phase el_nino or la_nina: weakest strength kept. Default: weak.",
)
@weather_skill.argument(
    "--by",
    choices=["event", "djf"],
    default="event",
    help="Phase from the event rule (event) or from the DJF value alone (djf). Default: event.",
)
@weather_skill.argument("--years", help="Keep ENSO years in YYYY or YYYY-YYYY. Default: all.")
@weather_skill.argument(
    "--include-provisional",
    action="store_true",
    help="Also keep years whose DJF is not observed yet or whose event is still running.",
)
@weather_skill.argument(
    "--emit",
    choices=["table", "years", "json"],
    default="table",
    help="stdout: table (default), years (space-separated) or json.",
)
def enso_classify(
    ds,
    variable,
    threshold,
    min_seasons,
    phase,
    min_strength,
    by,
    years,
    include_provisional,
    emit,
    **kwargs,
):
    """Classify ENSO years as El Niño, La Niña or neutral, graded by strength, from a RONI Zarr."""
    if threshold <= 0:
        raise UsageError("--threshold must be > 0.")
    if min_seasons < 1:
        raise UsageError("--min-seasons must be >= 1.")
    name, times, values = _series(ds, variable)
    rows = classify(times, values, threshold, min_seasons)
    chosen = select(rows, phase, min_strength, by, years, include_provisional)
    print(
        f"{name}: {times[0]:%Y-%m}..{times[-1]:%Y-%m}, {len(rows)} ENSO years, {len(chosen)} kept",
        file=sys.stderr,
    )
    if emit == "years":
        print(" ".join(str(r.year) for r in chosen))
    elif emit == "json":
        print(
            json.dumps(
                [
                    {
                        "year": r.year,
                        "label": _label(r.year),
                        "phase": _phase_name(r.phase),
                        "strength": STRENGTHS[r.strength],
                        "peak": None if r.peak != r.peak else round(r.peak, 2),
                        "djf": None if r.djf != r.djf else round(r.djf, 2),
                        "djf_phase": _phase_name(r.djf_phase),
                        "event": [r.event_start, r.event_end] if r.event_start else None,
                        "provisional": r.provisional,
                    }
                    for r in chosen
                ]
            )
        )
    else:
        _print_table(chosen)


if __name__ == "__main__":
    enso_classify()
