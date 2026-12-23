# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.2",
#   "pyyaml",
# ]
# ///
"""Plan a FEWS NET-style seasonal monitor for a region and issue date: the active seasons, each figure and fact block with the skill calls that make it, and the gaps to state."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from weather_skills_core import UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.0"

RECIPES = Path(__file__).resolve().parent.parent / "data" / "regions"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
# final CHIRPS reaches the USGS portal about three weeks after the month; until then use the preliminary layers
PRELIM_DAYS = 40


# --- calendar --------------------------------------------------------------------------------


# how old (days from its last day to the issue date) a month may be to stand in for a later one
MONTH_FALLBACK_DAYS = 45


def month_end(year: int, month: int) -> dt.date:
    return dt.date(year + (month == 12), month % 12 + 1, 1) - dt.timedelta(days=1)


def pentad_of(day: dt.date) -> int:
    return (day.month - 1) * 6 + min((day.day - 1) // 5, 5) + 1


def pentad_bounds(year: int, p: int) -> tuple[dt.date, dt.date]:
    month, k = (p - 1) // 6 + 1, (p - 1) % 6
    first = dt.date(year, month, 5 * k + 1)
    return first, (month_end(year, month) if k == 5 else first + dt.timedelta(days=4))


def last_pentad_end(day: dt.date) -> dt.date:
    """End of the last pentad that is complete on `day`."""
    first, last = pentad_bounds(day.year, pentad_of(day))
    return last if last <= day else first - dt.timedelta(days=1)


def shift_pentads(day: dt.date, n: int) -> tuple[int, int]:
    """(year, pentad) n pentads before the pentad holding `day`."""
    idx = day.year * 72 + pentad_of(day) - 1 - n
    return idx // 72, idx % 72 + 1


def last_dekad(day: dt.date) -> tuple[dt.date, dt.date]:
    """The last calendar dekad that is complete on `day`."""
    k = min((day.day - 1) // 10, 2)
    first = dt.date(day.year, day.month, 1 + 10 * k)
    last = month_end(day.year, day.month) if k == 2 else first + dt.timedelta(days=9)
    if last <= day:
        return first, last
    prev = first - dt.timedelta(days=1)
    return last_dekad(prev)


def label(a: dt.date, b: dt.date) -> str:
    """'1 Oct 2026-28 Feb 2027', '1-10 Feb 2027', '1 Jan-28 Feb 2027'."""
    if a.year != b.year:
        return f"{a.day} {MONTHS[a.month - 1]} {a.year}-{b.day} {MONTHS[b.month - 1]} {b.year}"
    if a.month != b.month:
        return f"{a.day} {MONTHS[a.month - 1]}-{b.day} {MONTHS[b.month - 1]} {b.year}"
    return f"{a.day}-{b.day} {MONTHS[a.month - 1]} {b.year}"


def dates(issue: dt.date, through: dt.date, today: dt.date) -> dict:
    p = pentad_of(through)
    d0, d1 = last_dekad(through)
    m_last = month_end(through.year, through.month)
    if m_last > through:
        prev = dt.date(through.year, through.month, 1) - dt.timedelta(days=1)
        m0, m1 = dt.date(prev.year, prev.month, 1), prev
    else:
        m0, m1 = dt.date(through.year, through.month, 1), m_last
    pm1 = m0 - dt.timedelta(days=1)
    pm0 = dt.date(pm1.year, pm1.month, 1)
    y6, p6 = shift_pentads(through, 5)
    y2, p2 = shift_pentads(through, 1)
    p6_start = pentad_bounds(y6, p6)[0]
    p2_start = pentad_bounds(y2, p2)[0]
    recent = (today - through).days < PRELIM_DAYS
    return {
        "issue_date": issue.isoformat(),
        "issue_label": f"{issue.day} {MONTH_NAMES[issue.month - 1]} {issue.year}",
        "issue_month": f"{issue:%Y-%m}",
        "data_through": through.isoformat(),
        "pentad": p,
        "pentad2": f"{p:02d}",
        "pentad_start": pentad_bounds(through.year, p)[0].isoformat(),
        "pentad_label": label(pentad_bounds(through.year, p)[0], through),
        "p2_start": p2_start.isoformat(),
        "p2_label": label(p2_start, through),
        "p6_start": p6_start.isoformat(),
        "p6_label": label(p6_start, through),
        "dekad_start": d0.isoformat(),
        "dekad_end": d1.isoformat(),
        "dekad_label": label(d0, d1),
        "month_start": m0.isoformat(),
        "month_end": m1.isoformat(),
        "month_label": f"{MONTH_NAMES[m0.month - 1]} {m0.year}",
        "prev_month_start": pm0.isoformat(),
        "prev_month_end": pm1.isoformat(),
        "prev_month_label": f"{MONTH_NAMES[pm0.month - 1]} {pm0.year}",
        # a monthly product not yet out for month_*: fall back a month only while that month is recent
        "month_fallback": (
            f"If {MONTH_NAMES[m0.month - 1]} {m0.year} is not published yet, rerun both the figure and the "
            f"numbers for {MONTH_NAMES[pm0.month - 1]} {pm0.year} (--end-time {pm1.isoformat()}, "
            f"--start-time {pm0.isoformat()}) and say which month the text describes."
            if (issue - pm1).days <= MONTH_FALLBACK_DAYS
            else f"If {MONTH_NAMES[m0.month - 1]} {m0.year} is not published yet, leave this figure and its "
            f"numbers out (an older month is too stale) and say in the text that it is not yet available."
        ),
        # final CHIRPS joined with the preliminary pentads after it (fews-net-fetch chirps-latest_*)
        "chirps_layer": "chirps-latest",
        "chirps_note": "final CHIRPS, the latest weeks preliminary" if recent else "final CHIRPS",
        "forecast_is_current": (today - issue).days <= 3,
    }


def season_vars(season: dict, through: dt.date) -> SimpleNamespace | None:
    """The season's variables if `through` falls in one of its months, else None."""
    if through.month not in season["months"]:
        return None
    sm = season["start_month"]
    y0 = through.year if through.month >= sm else through.year - 1
    start = dt.date(y0, sm, 1)
    n = (through.year * 72 + pentad_of(through)) - (start.year * 72 + pentad_of(start)) + 1
    extra = {k: v for k, v in season.items() if k not in ("id", "months", "start_month", "name")}
    return SimpleNamespace(
        id=season["id"],
        name=season["name"].format(y1=y0, y2=y0 + 1),
        start=start.isoformat(),
        label=label(start, through),
        pentads=n,
        pentads2=f"{n:02d}",
        year=through.year,
        **extra,
    )


# --- recipe expansion ------------------------------------------------------------------------


class _Vars(dict):
    def __missing__(self, key):
        raise UsageError(f"recipe uses an unknown variable {{{key}}}")


def fill(text: str, v: dict) -> str:
    return text.format_map(_Vars(v))


def applies(item: dict, v: dict, active: dict) -> bool:
    month = dt.date.fromisoformat(v["data_through"]).month
    if "months" in item and month not in item["months"]:
        return False
    if "season" in item and item["season"] not in active:
        return False
    if "when" in item:
        flag = item["when"]
        want = not flag.startswith("not ")
        if bool(v[flag.removeprefix("not ")]) != want:
            return False
    return True


def steps(items, v) -> list[dict]:
    out = []
    for s in items:
        if not applies(s, v, v["_active"]):
            continue
        step = {"skill": s["skill"], "args": fill(" ".join(s["args"].split()), v)}
        if s.get("note"):
            step["note"] = fill(s["note"], v)
        out.append(step)
    return out


def build_plan(
    recipe: dict, issue: dt.date, through: dt.date | None, today: dt.date
) -> tuple[dict, dict]:
    through = through or last_pentad_end(issue - dt.timedelta(days=recipe.get("data_lag_days", 2)))
    if through > issue:
        raise UsageError(f"--data-through {through} is after the issue date {issue}.")
    v = dates(issue, through, today)
    active = {}
    for s in recipe["seasons"]:
        sv = season_vars(s, through)
        if sv:
            active[s["id"]] = sv
    v.update(active)
    v["_active"] = active
    v.update(
        {
            k: fill(str(val), v) if isinstance(val, str) else val
            for k, val in recipe.get("vars", {}).items()
        }
    )

    figures, facts, run = [], [], []
    for item in recipe["figures"]:
        if not applies(item, v, active):
            continue
        n = len(figures) + 1
        v["n"] = n
        v["out"] = f"figures/fig{n}.png"
        fig = {
            "number": n,
            "id": item["id"],
            "file": f"figures/fig{n}.png",
            "shows": fill(item["shows"], v),
            "source_line": item["source_line"],
        }
        if item.get("note"):
            fig["note"] = fill(item["note"], v)
        fig_steps = steps(item.get("steps", []), v)
        run += [{"for": f"figure {n}", **s} for s in fig_steps]
        fact_ids = []
        for f in item.get("facts", []):
            if not applies(f, v, active):
                continue
            fact_ids.append(f["id"])
            fs = steps(f["steps"], v)
            run += [{"for": f"fact {f['id']}", **s} for s in fs]
            facts.append(f"facts/{f['id']}.json")
        fig["facts"] = (
            ", ".join(fact_ids)
            if fact_ids
            else "none (figure only; describe it qualitatively, no numbers)"
        )
        figures.append(fig)
    if not figures:
        months = sorted(
            {m for item in recipe["figures"] for m in item.get("months", [])}
            | {m for s in recipe.get("seasons", []) for m in s["months"]}
        )
        raise UsageError(
            f"No {recipe['region']} figure applies to data through {v['data_through']}: the recipe covers months "
            f"{', '.join(dt.date(2000, m, 1).strftime('%b') for m in months)}. Pick an issue date in those months."
        )
    context = {}
    for key, c in recipe.get("context", {}).items():
        if applies(c, v, active):
            run += [{"for": f"context {key}", **s} for s in steps(c["steps"], v)]
            context[key] = fill(c["file"], v)

    def texts(key):
        return [
            fill(t["text"] if isinstance(t, dict) else t, v)
            for t in recipe.get(key, [])
            if not isinstance(t, dict) or applies(t, v, active)
        ]

    plan = {
        "report": {
            "region": recipe["region"],
            "type": "seasonal-monitor",
            "issue_date": v["issue_date"],
            "data_through": v["data_through"],
            "run_date": today.isoformat(),
            "countries": list(recipe["countries"].values()),
            "profile": recipe["profile"],
        },
        "seasons": {
            "in_progress": [f"{s.name}: {s.label}" for s in active.values()],
            **({"ended": texts("seasons_ended")} if recipe.get("seasons_ended") else {}),
        },
        "figures": figures,
        "facts_parts": facts,
        "context": context,
        "run": run,
        "analyst_notes": [],
        "notes_for_writer": texts("notes_for_writer"),
        "gaps": texts("gaps"),
    }
    return plan, v


def format_steps(p: dict, first: int = 1, last: int | None = None) -> str:
    """The run list as numbered lines, for agents that can only see printed output."""
    run = p["run"]
    last = min(last or len(run), len(run))
    head = (
        f"# {p['report']['region']} seasonal monitor, issue {p['report']['issue_date']}, data through "
        f"{p['report']['data_through']}: steps {first}-{last} of {len(run)}. Run each from the plan's folder, "
        "in order; a step whose earlier step for the same item failed can be skipped."
    )
    # each figure's line and note print before its first step, since agents may not see plan.json
    owner, figs = {}, {f["number"]: f for f in p.get("figures", [])}
    for f in figs.values():
        owner[f"figure {f['number']}"] = f["number"]
        if not f.get("facts", "").startswith("none"):
            for fid in f["facts"].split(", "):
                owner[f"fact {fid}"] = f["number"]
    lines, shown = [head], set()
    for i in range(first, last + 1):
        step = run[i - 1]
        n = owner.get(step["for"])
        if n is not None and n not in shown:
            shown.add(n)
            lines.append(f"FIGURE {n}: {figs[n]['shows']}")
            if figs[n].get("note"):
                lines.append(f"  figure note: {figs[n]['note']}")
        lines.append(f"STEP {i} [{step['for']}] {step['skill']} {step['args']}")
        if step.get("note"):
            lines.append(f"  note: {step['note']}")
    if last < len(run):
        lines.append(f"# more: --show PLAN.json --steps {last + 1}-{len(run)}")
    return "\n".join(lines)


def _print(text: str) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(text)


@weather_skill(name="fewsnet-report-plan", version=_SKILL_VERSION)
@weather_skill.argument(
    "--region",
    help="Region recipe: southern_africa, east_africa, west_africa (--list-regions).",
)
@weather_skill.argument("--date", help="Issue date of the report, YYYY-MM-DD. Default: today.")
@weather_skill.argument(
    "--data-through",
    help="Last day of observed data, YYYY-MM-DD. Default: the end of the last complete pentad two days "
    "before the issue date.",
)
@weather_skill.argument(
    "--analyst-notes",
    type=Path,
    help="Text or markdown file of field reports and official statements (one per paragraph) to carry into the plan.",
)
@weather_skill.argument(
    "--list-regions", action="store_true", probe=True, help="Print the region recipes and exit."
)
@weather_skill.argument(
    "--show",
    type=Path,
    probe=True,
    help="Print the numbered run steps of an existing plan.json and exit (no -o).",
)
@weather_skill.argument(
    "--steps", help="With --show: a range of steps to print, e.g. 10-20. Default: all."
)
def plan(
    region=None,
    date=None,
    data_through=None,
    analyst_notes=None,
    list_regions=False,
    show=None,
    steps=None,
    output=None,
    **kwargs,
):
    """Plan a FEWS NET-style seasonal monitor for a region and issue date: the active seasons, each figure and fact block with the skill calls that make it, and the gaps to state."""
    import yaml

    names = sorted(p.stem for p in RECIPES.glob("*.yaml"))
    if list_regions:
        print("\n".join(names))
        return None
    if show is not None:
        if not Path(show).is_file():
            raise UsageError(f"no plan at {show}")
        first, last = 1, None
        if steps:
            try:
                a, _, b = steps.partition("-")
                first, last = int(a), int(b) if b else int(a)
            except ValueError:
                raise UsageError(f"--steps takes a range like 10-20, got {steps!r}.") from None
        _print(format_steps(json.loads(Path(show).read_text(encoding="utf-8")), first, last))
        return None
    if not region:
        raise UsageError("--region is required (or --show PLAN.json, --list-regions).")
    if output is None:
        raise UsageError("-o PLAN.json is required.")
    if region not in names:
        raise UsageError(f"no region recipe {region!r}; one of {', '.join(names)}.")
    recipe = yaml.safe_load((RECIPES / f"{region}.yaml").read_text(encoding="utf-8"))
    today = dt.datetime.now(dt.UTC).date()
    issue = date or today
    through = dt.date.fromisoformat(data_through) if data_through else None
    out = Path(output)
    if out.suffix.lower() != ".json":
        raise UsageError("-o must end in .json (the plan).")
    p, _ = build_plan(recipe, issue, through, today)
    if analyst_notes:
        text = Path(analyst_notes).read_text(encoding="utf-8")
        p["analyst_notes"] = [para.strip() for para in text.split("\n\n") if para.strip()]
        p["gaps"] = [g for g in p["gaps"] if "analyst_notes is empty" not in g]
    out.parent.mkdir(parents=True, exist_ok=True)
    # named areas for region-facts --groups travel with the plan
    if recipe.get("zones"):
        zones = out.parent / "zones.json"
        zones.write_text(
            json.dumps(recipe["zones"], indent=1, ensure_ascii=False), encoding="utf-8"
        )
        print(f"wrote {zones} (named areas for region-facts --groups)", file=sys.stderr)
    out.write_text(json.dumps(p, indent=1, ensure_ascii=False), encoding="utf-8")
    for line in p["seasons"]["in_progress"]:
        print(f"season: {line}", file=sys.stderr)
    print(
        f"{len(p['figures'])} figures, {len(p['facts_parts'])} fact blocks, {len(p['run'])} skill calls; "
        f"data through {p['report']['data_through']}",
        file=sys.stderr,
    )
    _print(format_steps(p))
    return out


if __name__ == "__main__":
    plan()
