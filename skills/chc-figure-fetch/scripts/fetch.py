# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.2",
#   "certifi",
# ]
# ///
"""Download a published Climate Hazards Center (UCSB) monitoring or forecast figure as a PNG."""

from __future__ import annotations

import datetime as dt
import email.utils
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from weather_skills_core import DataError, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.0"

ROOT = "https://data.chc.ucsb.edu"
BASE = f"{ROOT}/products"
SUBC = f"{ROOT}/experimental/SubC"
HEAT = f"{ROOT}/people/laura/Public/Heat_Monitor"
_USER_AGENT = "weather-skills chc-figure-fetch"
RETRY_SLEEPS_S = (5, 20)

PRODUCTS = (
    "early-estimate",
    "early-estimate-recent",
    "chirps-gefs",
    "wrsi",
    "nmme",
    "subc",
    "subc-bc",
    "heat-monitor",
)
EE_STATS = ("Total", "Anomaly", "POA", "SPI", "Rank", "SPPP")
EE_WINDOWS = (1, 2, 6, 12, 18)
# with_forecast maps add the 3 forecast pentads to the window in their file names (18 -> 21PentAccum)
EE_FORECAST_PENTADS = 3
SUBC_DAYS = (7, 15, 30)
SUBC_REGIONS = (
    "africa",
    "c_america",
    "cs_asia",
    "east_africa",
    "global",
    "se_asia",
    "southern_africa",
    "ukraine",
    "west_africa",
)
SUBC_STATS = ("mme", "anom", "ecmwf_mme", "weekly_mme", "weekly_anom")
SUBC_BC_REGIONS = ("EA", "SA", "WA")
SUBC_BC_STATS = {
    "total": "total_rainfall",
    "anomaly": "total_rainfall_anomaly",
    "pct_normal": "total_rainfall_pct_normal",
}
HEAT_STATS = ("GlobalHeat", "AgriHeat", "GlobalHeatIndex")
HEAT_WINDOWS = (1, 3, 6)
HEAT_THRESHOLDS = ("T50dry", "T80dry")
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
CG_STATS = ("total", "anom")
WRSI_REGIONS = ("East_Africa", "Southern_Africa", "West_Africa")
WRSI_LAYERS = (
    "CurrentSOS",
    "CurrentSOSAnomaly",
    "LikelySOS",
    "LikelySOSAnomaly",
    "SeasonProgress",
    "WRSI_Outlook",
    "WRSI_Outlook_Anomaly",
    "WRSI_Outlook_POA",
    "WRSI_Outlook_Probability",
    "BelowNormal_WRSI_Outlook_Probability",
)
NMME_REGIONS = (
    "Africa",
    "C_America",
    "C_Asia",
    "E_Africa",
    "Global",
    "SE_ASIA",
    "S_Africa",
    "W_Africa",
)


def _ssl_context():
    # The Windows CA store rejects data.chc.ucsb.edu's valid Let's Encrypt chain; certifi does not.
    import certifi

    return ssl.create_default_context(cafile=certifi.where())


def _request(url: str, *, method: str = "GET", missing_ok: bool = False):
    """Return (body or None for HEAD, headers), or None for a 404 when missing_ok."""
    req = urllib.request.Request(url, method=method, headers={"User-Agent": _USER_AGENT})
    for attempt, pause in enumerate((*RETRY_SLEEPS_S, None)):
        try:
            with urllib.request.urlopen(req, timeout=120, context=_ssl_context()) as resp:
                body = resp.read() if method == "GET" else None
                return body, resp.headers
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and missing_ok:
                return None
            if exc.code not in (429, 500, 502, 503, 504) or pause is None:
                raise DataError(f"{url}: HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            if pause is None:
                raise DataError(f"{url}: {getattr(exc, 'reason', exc)}") from None
        print(f"  retry {attempt + 1} for {url} in {pause} s", file=sys.stderr)
        time.sleep(pause)
    raise AssertionError("unreachable")


def list_folder(url: str) -> list[tuple[str, str]]:
    """(name, modified) for the files and folders of a CHC directory listing."""
    got = _request(url, missing_ok=True)
    if got is None:
        raise DataError(f"no such CHC folder: {url}")
    page = got[0].decode("utf-8", "replace")
    rows = re.findall(
        r'<a href="([^"?/][^"]*)" title="[^"]*">[^<]*</a></td>'
        r'<td class="size">[^<]*</td><td class="date">([^<]*)</td>',
        page,
    )
    return [(name, modified.strip()) for name, modified in rows]


# --- pentads ---------------------------------------------------------------------------------


def pentad_of(day: dt.date) -> int:
    """CHIRPS pentad of the year, 1-72: days 1-5, 6-10, 11-15, 16-20, 21-25 and 26-end of each month."""
    return (day.month - 1) * 6 + min((day.day - 1) // 5, 5) + 1


def pentad_bounds(year: int, pentad: int) -> tuple[dt.date, dt.date]:
    month, k = (pentad - 1) // 6 + 1, (pentad - 1) % 6
    first = dt.date(year, month, 5 * k + 1)
    if k == 5:
        last = (dt.date(year + (month == 12), month % 12 + 1, 1)) - dt.timedelta(days=1)
    else:
        last = first + dt.timedelta(days=4)
    return first, last


def season_start(season: str, last: dt.date) -> dt.date:
    """First day of an Early Estimates season such as oct_to_dec that runs through `last`."""
    m = re.fullmatch(r"([a-z]{3})_to_([a-z]{3})", season)
    if not m or m.group(1) not in MONTHS:
        raise UsageError(f"--season {season!r} is not of the form mon_to_mon (e.g. oct_to_dec).")
    month = MONTHS.index(m.group(1)) + 1
    year = last.year if month <= last.month else last.year - 1
    return dt.date(year, month, 1)


# --- URL resolution --------------------------------------------------------------------------


def _need(value, flag: str, product: str, choices=None):
    if value is None:
        hint = f" ({', '.join(map(str, choices))})" if choices else ""
        raise UsageError(f"--product {product} needs {flag}{hint}; use --list to see what exists.")
    return value


def resolve(product, region, season, crop, stat, mode, window, date, variable):
    """Return (folder URL, file name or None, period text) for the request.

    file name is None when the folder must be listed to find it (dated archive lookups).
    """
    if product == "early-estimate":
        region = _need(region, "--region", product)
        season = _need(season, "--season", product)
        stat = _need(stat, "--stat", product, EE_STATS)
        if stat not in EE_STATS:
            raise UsageError(f"--stat for early-estimate is one of {', '.join(EE_STATS)}.")
        folder = f"{BASE}/Early_Estimates/v3/Seasonal_Rainfall/{mode}/{region}/{season}/pngs/"
        if date is None:
            return (
                folder,
                f"{stat}_Current.png",
                "latest (CHC overwrites *_Current.png each pentad)",
            )
        p = pentad_of(date)
        first = season_start(season, pentad_bounds(date.year, p)[1])
        end = pentad_bounds(date.year, p)[1]
        pattern = rf"{stat}_\d+PentAccum_{date.year}_p{p:02d}\.png"
        return folder + "archive/", pattern, f"{first:%d %b %Y} - {end:%d %b %Y}"

    if product == "early-estimate-recent":
        region = _need(region, "--region", product)
        stat = _need(stat, "--stat", product, EE_STATS)
        window = _need(window, "--window", product, EE_WINDOWS)
        if window not in EE_WINDOWS:
            raise UsageError(f"--window is one of {', '.join(map(str, EE_WINDOWS))} pentads.")
        if mode == "with_forecast" and window == 1:
            raise UsageError("CHC has no 1-pentad with_forecast map; --window 2, 6, 12 or 18.")
        folder = f"{BASE}/Early_Estimates/v3/Recent_Rainfall/{mode}/moving_{window:02d}pentad/{region}/pngs/"
        n = window + (EE_FORECAST_PENTADS if mode == "with_forecast" else 0)
        what = f"{window} observed pentad(s)" + (" + 3 forecast pentads" if n > window else "")
        if date is None:
            return folder, f"{stat}_{n:02d}PentAccum_Current.png", f"latest {what}"
        p = pentad_of(date)
        end = pentad_bounds(date.year, p)[1]
        pattern = rf"{stat}_{n:02d}PentAccum_{date.year}_p{p:02d}\.png"
        return (
            folder + "archive/",
            pattern,
            f"{what}, archive tag pentad {p} (ending {end:%d %b %Y})",
        )

    if product == "chirps-gefs":
        region = _need(region, "--region", product)
        stat = (stat or "total").lower()
        if stat not in CG_STATS:
            raise UsageError("--stat for chirps-gefs is total or anom.")
        folder = f"{BASE}/CHIRPS-GEFS/v3/15_day/latest_pngs/"
        if date is None:
            return folder, f"c3g_{stat}_{region}.png", "latest 15-day forecast"
        return (
            folder + "archive/",
            re.escape(f"c3g_{stat}_{region}_{date:%Y.%m.%d}.png"),
            f"15-day forecast issued {date:%d %b %Y}",
        )

    if product == "wrsi":
        region = _need(region, "--region", product, WRSI_REGIONS)
        season = _need(season, "--season", product)
        crop = _need(crop, "--crop", product)
        stat = _need(stat, "--stat", product, WRSI_LAYERS)
        if date is not None:
            raise UsageError(
                "CHC keeps only the latest WRSI maps (WRSI/Latest); there is no dated archive. "
                "For a past dekad use fews-net-fetch --graphic (USGS publishes one PNG per dekad)."
            )
        folder = f"{BASE}/WRSI/Latest/{region}/{season}/{crop}/"
        return folder, f"{stat}.png", "latest WRSI run (dekad printed on the map)"

    if product == "nmme":
        region = _need(region, "--region", product, NMME_REGIONS)
        variable = variable or "prec_pctl_tercile"
        if date is not None:
            raise UsageError("CHC keeps only the latest NMME maps; --date is not supported.")
        folder = f"{BASE}/NMME/Latest/{region}/"
        name = f"plot_{region}_3month_{variable}_events_forecast_probability_IC_month.png"
        return folder, name, "latest NMME initial conditions (printed on the map)"

    if product == "subc":
        region = _need(region, "--region", product, SUBC_REGIONS)
        window = _need(window, "--window", product, SUBC_DAYS)
        if window not in SUBC_DAYS:
            raise UsageError(f"--window for subc is one of {', '.join(map(str, SUBC_DAYS))} days.")
        variable = variable or "pr"
        stat = stat or "mme"
        if stat not in SUBC_STATS:
            raise UsageError(f"--stat for subc is one of {', '.join(SUBC_STATS)}.")
        if stat.startswith("weekly") and window != 7:
            raise UsageError("the weekly_* SubC maps exist only with --window 7.")
        folder = f"{SUBC}/{window:02d}_day/{region}/"
        if date is None:
            return (
                folder,
                f"{variable}_{stat}_latest.png",
                f"latest SubC {window}-day outlook (init on the map)",
            )
        # archive/YYYYMMDD/<var>_<stat>_<N>d_<region>_<YYYYMMDD>.png (weekly_*: no <N>d)
        inits = sorted(
            n.rstrip("/") for n, _ in list_folder(folder + "archive/") if re.fullmatch(r"\d{8}/", n)
        )
        inits = [i for i in inits if i <= f"{date:%Y%m%d}"]
        if not inits:
            raise DataError(f"no archived SubC run on or before {date} in {folder}archive/.")
        init = inits[-1]
        mid = "" if stat.startswith("weekly") else f"_{window}d"
        return (
            f"{folder}archive/{init}/",
            f"{variable}_{stat}{mid}_{region}_{init}.png",
            f"SubC {window}-day outlook initialized {init[:4]}-{init[4:6]}-{init[6:]}",
        )

    if product == "subc-bc":
        region = _need(region, "--region", product, SUBC_BC_REGIONS)
        stat = stat or "anomaly"
        if stat not in SUBC_BC_STATS:
            raise UsageError(f"--stat for subc-bc is one of {', '.join(SUBC_BC_STATS)}.")
        # weekly issues (Thursdays) in Plots/YYYY-MM-DD/; take the newest on or before --date whose map exists
        plots = f"{BASE}/SubX/Plots/"
        issues = sorted(
            (
                n.rstrip("/")
                for n, _ in list_folder(plots)
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}/", n)
            ),
            reverse=True,
        )
        if date is not None:
            issues = [i for i in issues if i <= date.isoformat()]
        prefix = f"{region}_{SUBC_BC_STATS[stat]}_"
        for issue in issues[:4]:
            names = [
                n
                for n, _ in list_folder(plots + issue + "/")
                if re.fullmatch(
                    re.escape(prefix) + r"\d{4}-\d{2}-\d{2}_to_\d{4}-\d{2}-\d{2}\.png", n
                )
            ]
            if names:
                name = names[0]
                start, end = re.findall(r"\d{4}-\d{2}-\d{2}", name)[-2:]
                return (
                    plots + issue + "/",
                    name,
                    f"bias-corrected SubC 30-day outlook {start} to {end}",
                )
            print(f"no {prefix}*.png in issue {issue}; trying the week before", file=sys.stderr)
        raise DataError(f"no {prefix}*.png in the last {min(4, len(issues))} issues under {plots}.")

    if product == "heat-monitor":
        stat = stat or "GlobalHeat"
        if stat not in HEAT_STATS:
            raise UsageError(f"--stat for heat-monitor is one of {', '.join(HEAT_STATS)}.")
        sub = "Heat_Index" if stat == "GlobalHeatIndex" else "Tmax"
        if mode == "with_forecast":
            if sub == "Heat_Index":
                raise UsageError(
                    "the heat index has no forecast map; use --stat GlobalHeat or AgriHeat."
                )
            variable = variable or "T50dry"
            if variable not in HEAT_THRESHOLDS:
                raise UsageError(
                    f"--variable for the heat forecast is one of {', '.join(HEAT_THRESHOLDS)}."
                )
            folder = f"{HEAT}/Tmax/Forecast/"
            if date is None:
                return (
                    folder + "Latest/",
                    f"{stat}_15-day_forecast_{variable}.png",
                    "latest 15-day heat forecast",
                )
            pat = rf"{stat}_15-day_forecast_{variable}_(\d{{8}})_\d{{8}}\.png"
        else:
            window = window or 1
            if window not in HEAT_WINDOWS:
                raise UsageError(
                    f"--window for heat-monitor is one of {', '.join(map(str, HEAT_WINDOWS))} pentads."
                )
            folder = f"{HEAT}/{sub}/Observed/"
            if date is None:
                return (
                    folder + "Latest/",
                    f"{stat}-{window}pentad.png",
                    f"latest {window} pentad(s), global",
                )
            pat = rf"{stat}-{window}pentad_(\d{{8}})\.png"
        dated = sorted(
            (m.group(1), n)
            for n, _ in list_folder(folder + "Archive/")
            if (m := re.fullmatch(pat, n))
        )
        dated = [d for d in dated if d[0] <= f"{date:%Y%m%d}"]
        if not dated:
            raise DataError(
                f"no archived heat-monitor map matching {pat} on or before {date} in {folder}Archive/."
            )
        return folder + "Archive/", dated[-1][1], f"heat monitor map dated {dated[-1][0]}"

    raise UsageError(f"unknown --product {product!r}")


# products whose dated lookups resolve() finishes itself (it returns an exact file name)
RESOLVED_BY_DATE = ("subc", "subc-bc", "heat-monitor")


def _age_days(headers) -> tuple[str, float | None]:
    lm = headers.get("Last-Modified")
    if not lm:
        return "unknown", None
    when = email.utils.parsedate_to_datetime(lm)
    age = (dt.datetime.now(dt.UTC) - when).total_seconds() / 86400
    return when.strftime("%Y-%m-%d %H:%M UTC"), age


@weather_skill(name="chc-figure-fetch", version=_SKILL_VERSION)
@weather_skill.argument("--product", choices=list(PRODUCTS), required=True, help="Figure family.")
@weather_skill.argument(
    "--region",
    help="CHC region folder: africa_east, africa_southern, africa_west, asia_central_and_south, ... "
    "(early-estimate*); africa_east, haiti, central_asia, ... (chirps-gefs); East_Africa, ... (wrsi); "
    "E_Africa, S_Africa, ... (nmme); southern_africa, east_africa, west_africa, global, ... (subc); "
    "SA, EA, WA (subc-bc). heat-monitor maps are global and take no region.",
)
@weather_skill.argument(
    "--season", help="early-estimate: oct_to_dec, mar_to_sep, ...; wrsi: OctFeb_ShortRains, ..."
)
@weather_skill.argument(
    "--crop", help="wrsi only: Maize, Sorghum, Millet, Rangeland, ... (as CHC names the folder)."
)
@weather_skill.argument(
    "--stat",
    help="early-estimate*: Total, Anomaly, POA, SPI, Rank, SPPP; chirps-gefs: total or anom; "
    "wrsi: the layer, e.g. WRSI_Outlook_Anomaly, LikelySOSAnomaly; subc: mme (default), anom, ecmwf_mme, "
    "weekly_mme, weekly_anom; subc-bc: total, anomaly (default), pct_normal; heat-monitor: GlobalHeat "
    "(default), AgriHeat, GlobalHeatIndex.",
)
@weather_skill.argument(
    "--mode",
    choices=["observed", "with_forecast"],
    default="observed",
    help="early-estimate*: CHIRPS only, or CHIRPS continued by the CHIRPS-GEFS forecast; heat-monitor: "
    "observed pentads or the 15-day forecast. Default: observed.",
)
@weather_skill.argument(
    "--window",
    type=int,
    help="early-estimate-recent: 1, 2, 6, 12 or 18 observed pentads (with_forecast: 2-18, plus 3 forecast "
    "pentads); subc: 7, 15 or 30 days; heat-monitor: 1, 3 or 6 pentads (default 1).",
)
@weather_skill.argument(
    "--variable",
    help="nmme: prec_pctl_tercile (default), prec_pctl_moderate, prec_pctl_severe, prec_SPI_tercile, "
    "tref_pctl_tercile, ...; subc: pr (default), tas, tasmax, tasmin, tdps, ts; heat-monitor forecast: "
    "T50dry (default) or T80dry.",
)
@weather_skill.argument(
    "--date",
    help="Past issue, YYYY-MM-DD: early-estimate* take the CHIRPS pentad holding this day from the "
    "archive; chirps-gefs the forecast issued that day (CHC archives only some days); subc, subc-bc and "
    "heat-monitor the newest issue on or before that day. "
    "Default: the latest figure.",
)
@weather_skill.argument(
    "--max-age",
    type=float,
    help="Fail when the latest figure is older than this many days (catches CHC 'Latest' folders "
    "that stopped updating).",
)
@weather_skill.argument(
    "--list",
    action="store_true",
    probe=True,
    help="Print the files in the folder the other flags point to (name and date) and exit.",
)
def fetch(
    product,
    region,
    season,
    crop,
    stat,
    mode,
    window,
    variable,
    date,
    max_age,
    output=None,
    **kwargs,
):
    """Download a published Climate Hazards Center (UCSB) monitoring or forecast figure as a PNG."""
    if kwargs.get("list"):
        folder = _list_target(product, region, season, crop, mode, window)
        for name, modified in list_folder(folder):
            print(f"{name}\t{modified}")
        print(f"listed {folder}", file=sys.stderr)
        return None

    folder, name, period = resolve(
        product, region, season, crop, stat, mode, window, date, variable
    )
    if date is not None and product not in RESOLVED_BY_DATE:
        found = [n for n, _ in list_folder(folder) if re.fullmatch(name, n)]
        if not found:
            raise DataError(
                f"no archived {product} figure matching {name!r} in {folder}. "
                + (
                    "CHC archives only a few CHIRPS-GEFS PNGs; redraw it from data with "
                    "chirps-gefs-fetch --product 15day and chc-style-map."
                    if product == "chirps-gefs"
                    else "Run with --list to see which dates exist."
                )
            )
        name = max(found)
    url = folder + name
    got = _request(url, missing_ok=True)
    if got is None:
        raise DataError(
            f"{url} does not exist; run with --list (same flags, no --stat) to see what does."
        )
    body, headers = got
    if body[:8] != b"\x89PNG\r\n\x1a\n":
        raise DataError(f"{url} is not a PNG (Content-Type {headers.get('Content-Type')!r}).")
    modified, age = _age_days(headers)
    if max_age is not None and date is None:
        if age is None:
            raise DataError(f"{url} has no Last-Modified header; cannot check --max-age {max_age}.")
        if age > max_age:
            raise DataError(
                f"{url} was last modified {modified}, {age:.0f} days ago (> --max-age {max_age:g}). "
                "CHC has not updated this figure; do not present it as current."
            )
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(
        body
    )  # as published, byte for byte; the decorator adds provenance text chunks
    # Only the seasonal Early Estimates have GeoTIFFs beside the PNGs (Recent_Rainfall has none).
    tif = (
        url.replace("/pngs/", "/tifs/").removesuffix(".png") + ".tif"
        if "/Seasonal_Rainfall/" in url
        else None
    )
    print(f"source: {url}", file=sys.stderr)
    print(f"last modified: {modified}", file=sys.stderr)
    print(f"period: {period}", file=sys.stderr)
    if tif:
        print(f"data (GeoTIFF, same numbers): {tif}", file=sys.stderr)
    return output


def _list_target(product, region, season, crop, mode, window) -> str:
    if product == "early-estimate":
        if region and season:
            return f"{BASE}/Early_Estimates/v3/Seasonal_Rainfall/{mode}/{region}/{season}/pngs/"
        if region:
            return f"{BASE}/Early_Estimates/v3/Seasonal_Rainfall/{mode}/{region}/"
        return f"{BASE}/Early_Estimates/v3/Seasonal_Rainfall/{mode}/"
    if product == "early-estimate-recent":
        if window and region:
            return f"{BASE}/Early_Estimates/v3/Recent_Rainfall/{mode}/moving_{window:02d}pentad/{region}/pngs/"
        if window:
            return f"{BASE}/Early_Estimates/v3/Recent_Rainfall/{mode}/moving_{window:02d}pentad/"
        return f"{BASE}/Early_Estimates/v3/Recent_Rainfall/{mode}/"
    if product == "chirps-gefs":
        return f"{BASE}/CHIRPS-GEFS/v3/15_day/latest_pngs/"
    if product == "wrsi":
        parts = [p for p in (region, season, crop) if p]
        return f"{BASE}/WRSI/Latest/" + "".join(p + "/" for p in parts)
    if product == "nmme":
        return f"{BASE}/NMME/Latest/" + (f"{region}/" if region else "")
    if product == "subc":
        return (
            f"{SUBC}/{window:02d}_day/" + (f"{region}/" if region else "") if window else f"{SUBC}/"
        )
    if product == "subc-bc":
        return f"{BASE}/SubX/Plots/"
    if product == "heat-monitor":
        return (
            f"{HEAT}/Tmax/Forecast/Latest/"
            if mode == "with_forecast"
            else f"{HEAT}/Tmax/Observed/Latest/"
        )
    raise UsageError(f"unknown --product {product!r}")


if __name__ == "__main__":
    fetch()
