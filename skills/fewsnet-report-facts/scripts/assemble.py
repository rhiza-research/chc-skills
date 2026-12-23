# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.2",
#   "cftime",
#   "numpy",
#   "pandas",
#   "xarray",
#   "zarr>=3",
# ]
# ///
"""Assemble the facts pack for a FEWS NET-style report from its plan, the region-facts JSONs and the ENSO and IOD files: the only source of numbers for the writer."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from weather_skills_core import DataError, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.0"

GENERIC_NOTES = [
    "Numbers in the text must come from this file, as written or rounded to a whole number.",
    (
        "valid_share is the fraction of a unit's cells with data; below 0.2 the unit is not represented "
        "(e.g. WRSI only covers cropped areas where the season started) and its mean must not be generalized."
    ),
]
PLAN_KEYS = ("report", "seasons", "figures", "analyst_notes", "gaps")


def enso_block(path: Path) -> dict:
    import xarray as xr

    ds = xr.open_zarr(path)
    for key in ("issued", "alert_status", "synopsis"):
        if key not in ds.attrs:
            raise DataError(
                f"{path} has no {key!r} attribute; make it with iod-enso-fetch --index cpc-enso-outlook."
            )
    block = {
        "source": "NOAA CPC ENSO Diagnostic Discussion (iod-enso-fetch --index cpc-enso-outlook)",
        "issued": ds.attrs["issued"],
        "alert_status": ds.attrs["alert_status"],
        "synopsis": ds.attrs["synopsis"],
    }
    if "prob_el_nino" not in ds:  # an archived discussion: CPC keeps no probability tables
        block["note"] = "Probability tables are not archived for this issue; use only the synopsis."
        return block
    block["source"] = (
        "NOAA CPC ENSO Diagnostic Discussion and official ENSO outlook (iod-enso-fetch --index cpc-enso-outlook)"
    )
    block["probabilities_pct_by_season"] = {
        str(s): f"La Niña {int(ln)}%, neutral {int(ne)}%, El Niño {int(en)}%"
        for s, ln, ne, en in zip(
            ds.season.values,
            ds.prob_la_nina.values,
            ds.prob_neutral.values,
            ds.prob_el_nino.values,
            strict=True,
        )
    }
    if "roni_outlook" in ds:
        block["roni_outlook_median_degC_by_season"] = {
            str(s): round(float(v), 2)
            for s, v in zip(
                ds.season.values, ds.roni_outlook.sel(percentile=50).values, strict=True
            )
        }
    return block


def iod_block(path: Path, as_of: str) -> dict:
    import pandas as pd
    import xarray as xr

    ds = xr.open_zarr(path)
    da = ds[next(iter(ds.data_vars))].sel(time=slice(None, as_of))
    if da.sizes.get("time", 0) == 0:
        raise DataError(f"{path} has no IOD value on or before {as_of}.")
    last = da.isel(time=-1)
    return {
        "source": "Bureau of Meteorology weekly Indian Ocean Dipole index (iod-enso-fetch --index iod)",
        "thresholds": "positive IOD event above +0.4 degC, negative below -0.4 degC (BoM)",
        "latest_week": str(pd.Timestamp(last.time.values).date()),
        "latest_value_degC": round(float(last), 2),
        "last_6_weeks_degC": [round(float(v), 2) for v in da.isel(time=slice(-6, None)).values],
    }


def compact(part: dict, min_share: float) -> dict:
    for key in ("name", "describe", "countries"):
        if key not in part:
            raise DataError(f"a fact JSON has no {key!r}; make fact blocks with region-facts.")
    out = {
        "describe": part["describe"],
        "units": part.get("units"),
        "source": part.get("source"),
        "countries": [
            {
                k: r.get(k)
                for k in ("name", "mean", "median", "area_pct", "valid_share")
                if r.get(k) is not None
            }
            for r in part["countries"]
        ],
    }
    if part.get("preliminary_from"):
        out["preliminary_from"] = part["preliminary_from"]
    if part.get("admin_1"):
        out["lowest_admin_1"] = part.get("lowest_admin_1")
        out["highest_admin_1"] = part.get("highest_admin_1")
        out["admin_1_means"] = {
            f"{r['name']} ({r['country']})": r["mean"]
            for r in part["admin_1"]
            if r.get("valid_share", 0) >= min_share and r.get("mean") is not None
        }
    if part.get("zones"):
        out["zones"] = {
            r["name"]: {
                k: r.get(k) for k in ("mean", "area_pct", "valid_share") if r.get(k) is not None
            }
            for r in part["zones"]
        }
    return out


OVERVIEW_KEYS = (
    "report",
    "seasons",
    "figures",
    "analyst_notes",
    "gaps",
    "notes_for_writer",
    "context",
)


def overview(facts: dict) -> str:
    """Everything but the fact blocks, plus a one-line index of the blocks."""
    head = {k: facts[k] for k in OVERVIEW_KEYS if k in facts}
    lines = [
        "# facts pack overview (the fact blocks are listed at the end)",
        json.dumps(head, indent=1, ensure_ascii=False),
    ]
    blocks = facts.get("observations_and_forecasts", {})
    lines.append(
        f"# {len(blocks)} fact blocks; print each with --show FACTS.json --block NAME (or --block all):"
    )
    for name, b in blocks.items():
        lines.append(f"- {name}: {b.get('describe')} [{b.get('units')}]")
    return "\n".join(lines)


def _print(text: str) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(text)


def compact_text(block: dict) -> str:
    """One line per country, admin-1 unit or zone, so a block reads as a short table."""
    lines = []
    for key, val in block.items():
        if isinstance(val, list):
            lines.append(f"{key}:")
            lines += [f"  {json.dumps(v, ensure_ascii=False)}" for v in val]
        elif isinstance(val, dict):
            lines.append(f"{key}:")
            lines += [f"  {k}: {json.dumps(v, ensure_ascii=False)}" for k, v in val.items()]
        else:
            lines.append(f"{key}: {val}")
    return "\n".join(lines)


def show_pack(path: Path, block: list[str] | None) -> None:
    if not path.is_file():
        raise UsageError(f"no facts pack at {path}")
    facts = json.loads(path.read_text(encoding="utf-8"))
    if not block:
        _print(overview(facts))
        return
    blocks = facts.get("observations_and_forecasts", {})
    names = list(blocks) if block == ["all"] else block
    unknown = [n for n in names if n not in blocks]
    if unknown:
        raise UsageError(f"no fact block {', '.join(unknown)}; the pack has {', '.join(blocks)}.")
    for n in names:
        _print(f"# fact block {n}\n" + compact_text(blocks[n]))


@weather_skill(name="fewsnet-report-facts", version=_SKILL_VERSION)
@weather_skill.argument("--plan", type=Path, help="plan.json from fewsnet-report-plan.")
@weather_skill.argument(
    "--show",
    type=Path,
    probe=True,
    help="Print an existing facts.json and exit (no -o): the overview, or the blocks named with --block.",
)
@weather_skill.argument(
    "--block",
    action="append",
    help="With --show: a fact block to print in full (repeat), or all. Default: the overview.",
)
@weather_skill.argument(
    "--part",
    type=Path,
    action="append",
    help="A region-facts JSON (repeat). Default: the plan's facts_parts, relative to the plan's folder.",
)
@weather_skill.argument(
    "--context",
    action="append",
    help="KEY=PATH for a context file: enso=enso.zarr (iod-enso-fetch --index cpc-enso-outlook), "
    "iod=iod.zarr (--index iod). Default: the plan's context, relative to its folder.",
)
@weather_skill.argument(
    "--min-share",
    type=float,
    default=0.2,
    help="Admin-1 units with less data coverage (valid_share) are left out of admin_1_means. Default: 0.2.",
)
def assemble(
    plan=None, part=None, context=None, min_share=0.2, show=None, block=None, output=None, **kwargs
):
    """Assemble the facts pack for a FEWS NET-style report from its plan, the region-facts JSONs and the ENSO and IOD files."""
    if show is not None:
        show_pack(Path(show), block)
        return None
    if plan is None or output is None:
        raise UsageError("--plan PLAN.json and -o FACTS.json are required (or --show FACTS.json).")
    plan_path = Path(plan)
    if not plan_path.is_file():
        raise UsageError(f"no plan at {plan_path}")
    p = json.loads(plan_path.read_text(encoding="utf-8"))
    base = plan_path.parent
    facts = {k: p[k] for k in PLAN_KEYS if k in p}
    facts["notes_for_writer"] = [*GENERIC_NOTES, *p.get("notes_for_writer", [])]

    ctx = {k: base / v for k, v in p.get("context", {}).items()}
    for item in context or []:
        if "=" not in item:
            raise UsageError(f"--context takes KEY=PATH, got {item!r}.")
        k, v = item.split("=", 1)
        ctx[k] = Path(v)
    facts["context"] = {}
    for key, path in ctx.items():
        if not path.exists():
            raise DataError(
                f"context {key}: {path} does not exist; run the plan's context step first."
            )
        if key == "enso":
            facts["context"]["enso"] = enso_block(path)
        elif key == "iod":
            facts["context"]["iod"] = iod_block(path, str(p["report"]["issue_date"]))
        else:
            raise UsageError(f"unknown context {key!r}; enso or iod.")

    parts = [Path(x) for x in part] if part else [base / x for x in p.get("facts_parts", [])]
    missing = [str(x) for x in parts if not x.is_file()]
    if missing:
        raise DataError(
            f"{len(missing)} fact JSON(s) missing: {', '.join(missing)}. Run their plan steps, or pass the "
            "ones that exist with --part and remove the figures that need the others from the plan."
        )
    facts["observations_and_forecasts"] = {}
    for x in parts:
        block = json.loads(x.read_text(encoding="utf-8"))
        facts["observations_and_forecasts"][block["name"]] = compact(block, min_share)

    wanted = {
        f.strip()
        for fig in p.get("figures", [])
        if not str(fig.get("facts", "")).startswith("none")
        for f in str(fig.get("facts", "")).split(",")
    }
    unknown = {w for w in wanted if w} - set(facts["observations_and_forecasts"])
    if unknown:
        print(
            f"WARNING: figures name fact blocks that are not in the pack: {', '.join(sorted(unknown))}",
            file=sys.stderr,
        )
    out = Path(output)
    if out.suffix.lower() != ".json":
        raise UsageError("-o must end in .json (the facts pack).")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(facts, indent=1, ensure_ascii=False), encoding="utf-8")
    print(
        f"{len(parts)} fact blocks, context: {', '.join(facts['context']) or 'none'}; "
        f"{out.stat().st_size // 1024} KB",
        file=sys.stderr,
    )
    _print(overview(facts))
    return out


if __name__ == "__main__":
    assemble()
