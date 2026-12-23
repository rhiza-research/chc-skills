# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.2",
# ]
# ///
"""Print the instructions for writing a FEWS NET-style seasonal monitor: workflow, writing task, style, template and region profile."""

from __future__ import annotations

import sys
from pathlib import Path

from weather_skills_core import UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.0"

REFS = Path(__file__).resolve().parent.parent / "references"
# printed in this order; "region" is the profile chosen with --region
PARTS = ("system", "task", "region", "style", "template", "html", "sections", "facts_spec", "qa")
DEFAULT_PARTS = ("system", "task", "region", "style", "template", "html", "sections", "qa")


def regions() -> list[str]:
    return sorted(p.stem for p in (REFS / "regions").glob("*.md"))


@weather_skill(name="fewsnet-report-brief", version=_SKILL_VERSION, output=False)
@weather_skill.argument(
    "--region",
    help="Region profile: southern_africa, east_africa, west_africa, afghanistan_central_asia, "
    "latin_america_caribbean. Required when the region part is printed.",
)
@weather_skill.argument(
    "--part",
    action="append",
    choices=list(PARTS),
    help="Print only these parts (repeat). Default: all but facts_spec.",
)
@weather_skill.argument(
    "--list-regions", action="store_true", help="Print the region profiles and exit."
)
def brief(region, part, list_regions, **kwargs):
    """Print the instructions for writing a FEWS NET-style seasonal monitor: workflow, writing task, style, template and region profile."""
    if list_regions:
        print("\n".join(regions()))
        return
    # the profiles hold arrows and degree signs; a Windows console defaults to cp1252
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parts = part or list(DEFAULT_PARTS)
    if "region" in parts:
        if not region:
            raise UsageError(f"--region is needed for the region profile: {', '.join(regions())}.")
        if region not in regions():
            raise UsageError(f"no region profile {region!r}; one of {', '.join(regions())}.")
    for name in [p for p in PARTS if p in parts]:
        path = REFS / "regions" / f"{region}.md" if name == "region" else REFS / f"{name}.md"
        print(f"\n<!-- part: {name} -->\n")
        print(path.read_text(encoding="utf-8").strip())
    return


if __name__ == "__main__":
    brief()
