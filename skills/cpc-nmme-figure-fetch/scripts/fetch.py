# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.2",
# ]
# ///
"""Download a NOAA CPC international NMME forecast map (monthly or seasonal) as a PNG."""

from __future__ import annotations

import datetime as dt
import sys
import urllib.error
import urllib.request
from pathlib import Path

from weather_skills_core import DataError, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.0"

BASE = "https://www.cpc.ncep.noaa.gov/products/international/nmme"
_USER_AGENT = "Mozilla/5.0 (weather-skills cpc-nmme-figure-fetch)"
REGIONS = ("africa", "camerica", "casia", "easia", "global", "maritime", "samerica", "sasia")
MODELS = ("nmme", "cfsv2", "cmc1", "cmc2", "ncar_ccsm4", "ncar_cesm1", "gfdl_spear", "nasa_geos")
KINDS = {
    # --kind: (file tag, folder stem, model forced)
    "anom": ("anom", "plots", None),
    "stdanom": ("sdan", "plots", None),
    "prob": ("3catprb", "probabilistic", "nmme"),
}
MON = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _add_months(year: int, month: int, n: int) -> tuple[int, int]:
    k = year * 12 + (month - 1) + n
    return k // 12, k % 12 + 1


def file_url(region, var, kind, model, ic: tuple[int, int], lead: int, seasonal: bool) -> str:
    tag, stem, forced = KINDS[kind]
    model = forced or model
    y, m = _add_months(*ic, lead)
    target = f"{MON[m - 1]}{y}"
    if seasonal:
        y2, m2 = _add_months(y, m, 2)
        target += f"-{MON[m2 - 1]}{y2}"
    folder = f"{stem}_{'seasonal' if seasonal else 'monthly'}"
    return f"{BASE}/{folder}/{region}_{model}_{var}_{tag}_{MON[ic[1] - 1]}IC_{target}.png"


def _get(url: str) -> tuple[bytes, str] | None:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.read(), resp.headers.get("Last-Modified", "unknown")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise DataError(f"{url}: HTTP {exc.code}") from None
    except urllib.error.URLError as exc:
        raise DataError(f"{url}: {exc.reason}") from None


@weather_skill(name="cpc-nmme-figure-fetch", version=_SKILL_VERSION)
@weather_skill.argument(
    "--region", choices=list(REGIONS), default="africa", help="CPC map domain. Default: africa."
)
@weather_skill.argument(
    "--var",
    choices=["prec", "tmp2m"],
    default="prec",
    help="Precipitation or 2 m temperature. Default: prec.",
)
@weather_skill.argument(
    "--kind",
    choices=list(KINDS),
    default="anom",
    help="anom: ensemble-mean anomaly (mm/day or K); stdanom: standardized anomaly; prob: tercile "
    "probabilities (NMME only). Default: anom.",
)
@weather_skill.argument(
    "--model",
    choices=list(MODELS),
    default="nmme",
    help="Multi-model mean or one model. Default: nmme.",
)
@weather_skill.argument(
    "--ic",
    help="Initial-conditions month, YYYY-MM. Default: the newest of this month and last month that CPC has published.",
)
@weather_skill.argument(
    "--lead",
    type=int,
    default=1,
    help="Months from the IC month to the target (1 = next month). Default: 1.",
)
@weather_skill.argument(
    "--seasonal", action="store_true", help="The 3-month season starting at the target month."
)
def fetch(region, var, kind, model, ic, lead, seasonal, output, **kwargs):
    """Download a NOAA CPC international NMME forecast map (monthly or seasonal) as a PNG."""
    if lead < 0 or lead > 7:
        raise UsageError("--lead is 0-7 months.")
    if ic:
        try:
            year, month = map(int, ic.split("-"))
            candidates = [(year, month)]
        except ValueError:
            raise UsageError(f"--ic {ic!r} is not YYYY-MM.") from None
    else:
        today = dt.datetime.now(dt.UTC).date()
        candidates = [(today.year, today.month), _add_months(today.year, today.month, -1)]
    tried = []
    for cand in candidates:
        url = file_url(region, var, kind, model, cand, lead, seasonal)
        got = _get(url)
        tried.append(url)
        if got:
            break
    else:
        raise DataError("CPC has no such map; tried: " + ", ".join(tried))
    body, modified = got
    if body[:8] != b"\x89PNG\r\n\x1a\n":
        raise DataError(f"{url} is not a PNG")
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(body)
    print(f"source: {url}", file=sys.stderr)
    print(f"last modified: {modified}", file=sys.stderr)
    print(f"initial conditions: {MON[cand[1] - 1]} {cand[0]}", file=sys.stderr)
    return out


if __name__ == "__main__":
    fetch()
