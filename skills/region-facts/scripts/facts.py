# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.2",
#   "certifi",
#   "cftime",
#   "numpy",
#   "rasterio",
#   "shapely>=2",
#   "xarray",
#   "zarr>=3",
# ]
# ///
"""Summarize one gridded field per country and admin-1 unit as text-ready facts (JSON)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from weather_skills_core import DataError, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.0"


def parse_classes(text: str | None) -> list[tuple[str, str, float]]:
    """'<75,<90,>110' -> [('<75', '<', 75.0), ...]."""
    out = []
    for tok in (text or "").split(","):
        tok = tok.strip()
        if not tok:
            continue
        m = re.fullmatch(r"(<=|>=|<|>)\s*(-?\d+(?:\.\d+)?)", tok)
        if not m:
            raise UsageError(f"--classes item {tok!r} is not like <75 or >=110.")
        out.append((tok, m.group(1), float(m.group(2))))
    return out


def read_tif(path_or_url: str, bbox):
    """GeoTIFF (path or https URL) -> (values float with NaN, lats descending/ascending, lons, units)."""
    import numpy as np
    import rasterio
    from rasterio.windows import from_bounds

    src_name = path_or_url
    env = {"GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR"}
    if path_or_url.startswith(("http://", "https://")):
        import certifi

        src_name = "/vsicurl/" + path_or_url
        env["CURL_CA_BUNDLE"] = certifi.where()
    try:
        with rasterio.Env(**env), rasterio.open(src_name) as src:
            t = src.transform
            window = None
            if bbox is not None:
                n, w, s, e = bbox
                window = from_bounds(w, s, e, n, t).round_offsets().round_lengths()
            values = src.read(1, window=window).astype("float64")
            if src.nodata is not None:
                values[values == src.nodata] = np.nan
            values[values <= -9999] = np.nan  # CHC fill
            wt = src.window_transform(window) if window is not None else t
            lons = wt.c + wt.a * (np.arange(values.shape[1]) + 0.5)
            lats = wt.f + wt.e * (np.arange(values.shape[0]) + 0.5)
            units = src.tags().get("units", "")
    except rasterio.errors.RasterioIOError as exc:
        raise DataError(f"cannot read {path_or_url}: {exc}") from None
    return values, lats, lons, units


def zonal(values, lats, lons, features, classes, nd=1):
    """Area-weighted statistics of `values` inside each feature."""
    import numpy as np
    import shapely
    from shapely.geometry import shape

    lon2, lat2 = np.meshgrid(lons, lats)
    weight = np.cos(np.deg2rad(lat2))
    rows = []
    for f in features:
        geom = shape(f["geometry"])
        minx, miny, maxx, maxy = geom.bounds
        box = (lon2 >= minx) & (lon2 <= maxx) & (lat2 >= miny) & (lat2 <= maxy)
        if not box.any():
            continue
        inside = np.zeros_like(box)
        shapely.prepare(geom)
        inside[box] = shapely.contains_xy(geom, lon2[box], lat2[box])
        v, wgt = values[inside], weight[inside]
        ok = np.isfinite(v)
        p = f["properties"]
        row = {
            "name": p.get("name"),
            "country": p.get("country"),
            "level": p.get("level"),
            "cells": int(inside.sum()),
            "valid_share": round(float(ok.mean()), 2) if inside.any() else 0.0,
        }
        if ok.sum() >= 3:
            v, wgt = v[ok], wgt[ok]
            row["mean"] = round(float(np.average(v, weights=wgt)), nd)
            row["median"] = round(float(np.median(v)), nd)
            row["p10"] = round(float(np.percentile(v, 10)), nd)
            row["p90"] = round(float(np.percentile(v, 90)), nd)
            ops = {"<": np.less, "<=": np.less_equal, ">": np.greater, ">=": np.greater_equal}
            row["area_pct"] = {
                label: round(100 * float(wgt[ops[op](v, thr)].sum() / wgt.sum()))
                for label, op, thr in classes
            }
        rows.append(row)
    return rows


def zone_features(zones, zone_field, groups, bbox) -> list[dict]:
    """Features for --zones (a GeoJSON) and --groups (unions of named admin units), level 'zone'."""
    out = []
    if zones:
        gj = json.loads(Path(zones).read_text(encoding="utf-8"))
        feats = gj["features"] if gj.get("type") == "FeatureCollection" else [gj]
        for i, f in enumerate(feats):
            props = f.get("properties") or {}
            label = props.get(zone_field)
            if not label:
                raise UsageError(
                    f"--zones feature {i} has no property {zone_field!r}; set --zone-field."
                )
            out.append(
                {
                    "geometry": f["geometry"],
                    "properties": {
                        "name": str(label),
                        "country": props.get("country"),
                        "level": "zone",
                    },
                }
            )
    if groups:
        import shapely
        from shapely.geometry import mapping, shape
        from weather_skills_core.region import bbox_from_feature, level_features

        spec = json.loads(Path(groups).read_text(encoding="utf-8"))
        countries = {f["properties"]["name"]: f for f in level_features("country")}
        cache: dict[tuple[str, str], list[dict]] = {}
        for label, g in spec.items():
            lvl = g.get("level", "admin_1")
            if lvl not in ("admin_1", "admin_2"):
                raise UsageError(
                    f"--groups {label!r}: level must be admin_1 or admin_2, not {lvl!r}."
                )
            if g.get("country") not in countries:
                raise UsageError(f"--groups {label!r}: unknown country {g.get('country')!r}.")
            key = (lvl, g["country"])
            if key not in cache:
                # only this country's box, so admin_2 is downloaded for it (and its neighbours) alone
                n, w, s, e = bbox_from_feature(countries[g["country"]])
                box = (n - 0.1, w + 0.1, s + 0.1, e - 0.1)
                cache[key] = [
                    f
                    for f in level_features(lvl, box)
                    if f["properties"].get("country") == g["country"]
                ]
            pool = cache[key]
            names = {f["properties"]["name"] for f in pool}
            missing = [u for u in g.get("units", []) if u not in names]
            if missing or not g.get("units"):
                raise UsageError(
                    f"--groups {label!r}: no {lvl} unit(s) {missing or '(none listed)'} in {g.get('country')!r}; "
                    f"known: {', '.join(sorted(names))}"
                )
            geom = shapely.unary_union(
                [shape(f["geometry"]) for f in pool if f["properties"]["name"] in g["units"]]
            )
            out.append(
                {
                    "geometry": mapping(geom),
                    "properties": {"name": label, "country": g.get("country"), "level": "zone"},
                }
            )
    return out


@weather_skill(name="region-facts", version=_SKILL_VERSION)
@weather_skill.argument("--zarr", help="Input Zarr path (use with --var).")
@weather_skill.argument(
    "--var", help="Data variable of --zarr; reduced to 2-D (size-1 dims dropped, or --time-index)."
)
@weather_skill.argument(
    "--time-index", type=int, help="Pick this position along time/step when the field has several."
)
@weather_skill.argument(
    "--tif", help="Or a GeoTIFF path or https URL (e.g. a CHC Early Estimates tif)."
)
@weather_skill.argument(
    "--name", required=True, help="Short id of this fact block, e.g. season_poa."
)
@weather_skill.argument(
    "--describe", required=True, help="What the field is, with period and units, for the writer."
)
@weather_skill.argument(
    "--units", help="Units, if the source does not carry them (e.g. '%% of 1991-2020 average')."
)
@weather_skill.argument(
    "--countries", required=True, help="ISO3 codes, comma separated (KEN,ETH,SOM)."
)
@weather_skill.argument(
    "--level", choices=["country", "admin_1", "both"], default="both", help="Default: both."
)
@weather_skill.argument(
    "--classes",
    help="Area shares to report, e.g. '<75,<90,>110,>125' (percent of each unit's area).",
)
@weather_skill.argument("--source", help="Source line (URL or skill call) to carry into the facts.")
@weather_skill.argument(
    "--zones",
    help="GeoJSON of extra areas (livelihood zones, basins, a woreda) to summarize too; each feature's "
    "properties.name (or --zone-field) names it, properties.country is optional.",
)
@weather_skill.argument(
    "--zone-field", default="name", help="Property that names a --zones feature. Default: name."
)
@weather_skill.argument(
    "--groups",
    help="JSON file of named areas built from admin units: "
    '{"Karamoja": {"country": "Uganda", "level": "admin_2", "units": ["Dodoth", "Jie", ...]}}. '
    "Each is the union of its units (geoBoundaries names) and is summarized like a zone.",
)
@weather_skill.argument(
    "--decimals", type=int, default=1, help="Decimals for the statistics (2 for NDVI). Default: 1."
)
def facts(
    zarr,
    var,
    time_index,
    tif,
    name,
    describe,
    units,
    countries,
    level,
    classes,
    source,
    decimals,
    output,
    zones=None,
    zone_field="name",
    groups=None,
    **kwargs,
):
    """Summarize one gridded field per country and admin-1 unit as text-ready facts (JSON)."""
    import os

    import certifi
    import numpy as np
    from weather_skills_core.region import level_features

    # core downloads geoBoundaries with Python's default SSL context; on Windows that CA store rejects
    # valid Let's Encrypt chains. Point the default context at certifi for this process only.
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    if bool(zarr) == bool(tif):
        raise UsageError("give exactly one of --zarr (with --var) or --tif.")
    isos = [c.strip().upper() for c in countries.split(",") if c.strip()]
    country_feats = [f for f in level_features("country") if f["properties"].get("iso3") in isos]
    missing = set(isos) - {f["properties"]["iso3"] for f in country_feats}
    if missing:
        raise UsageError(f"unknown ISO3 code(s): {', '.join(sorted(missing))}")
    # bbox of the countries, padded, to read only what is needed
    from weather_skills_core.region import bbox_from_feature

    bbs = [bbox_from_feature(f) for f in country_feats]
    bbox = (
        max(b[0] for b in bbs) + 0.5,
        min(b[1] for b in bbs) - 0.5,
        min(b[2] for b in bbs) - 0.5,
        max(b[3] for b in bbs) + 0.5,
    )

    if tif:
        values, lats, lons, file_units = read_tif(tif, bbox)
        units = units or file_units or "unknown"
        src = source or tif
        prelim = None
    else:
        import xarray as xr

        ds = xr.open_zarr(zarr)
        if not var or var not in ds:
            raise UsageError(
                f"--var must name a variable of {zarr}: {', '.join(map(str, ds.data_vars))}"
            )
        da = ds[var]
        for dim in ("time", "step", "valid_time"):
            if dim in da.dims and da.sizes[dim] > 1:
                if time_index is None:
                    raise UsageError(f"{var} has {da.sizes[dim]} {dim} values; pass --time-index.")
                da = da.isel({dim: time_index})
        da = da.squeeze(drop=True)
        latn = next(n for n in ("latitude", "lat") if n in da.dims)
        lonn = next(n for n in ("longitude", "lon") if n in da.dims)
        da = da.transpose(latn, lonn)
        values, lats, lons = da.values.astype("float64"), da[latn].values, da[lonn].values
        units = units or da.attrs.get("units", "unknown")
        src = source or f"{zarr}:{var}"
        # fetchers that join final and preliminary data stamp where the preliminary part starts
        prelim = ds.attrs.get("preliminary_from")
        if prelim in (None, "", "none"):
            prelim = None
        elif "time" in da.coords and str(da["time"].values)[:10] < prelim:
            prelim = None  # the chosen time is before the preliminary periods
    if not np.isfinite(values).any():
        raise DataError("the field is all missing inside the countries' box.")

    cls = parse_classes(classes)
    feats = []
    if level in ("country", "both"):
        feats += country_feats
    if level in ("admin_1", "both"):
        admin = level_features("admin_1", bbox)
        feats += [
            f
            for f in admin
            if f["properties"].get("country") in {c["properties"]["name"] for c in country_feats}
        ]
    feats += zone_features(zones, zone_field, groups, bbox)
    rows = zonal(values, lats, lons, feats, cls, decimals)
    if not rows:
        raise DataError("no grid cells fall inside the requested units.")

    admin_rows = [r for r in rows if r["level"] == "admin_1" and "mean" in r]
    ranked = sorted(admin_rows, key=lambda r: r["mean"])
    if prelim and describe:
        describe = f"{describe} (preliminary data from {prelim})"
    out = {
        "name": name,
        "describe": describe,
        "units": units,
        "source": src,
        "countries": [r for r in rows if r["level"] == "country"],
        "lowest_admin_1": [
            {"name": r["name"], "country": r["country"], "mean": r["mean"]} for r in ranked[:8]
        ],
        "highest_admin_1": [
            {"name": r["name"], "country": r["country"], "mean": r["mean"]}
            for r in ranked[::-1][:8]
        ],
        "admin_1": admin_rows,
    }
    if prelim:
        out["preliminary_from"] = prelim
    zone_rows = [r for r in rows if r["level"] == "zone"]
    if zone_rows:
        out["zones"] = zone_rows
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    for r in out["countries"]:
        print(f"{r['name']}: mean {r.get('mean')} {units} {r.get('area_pct', '')}", file=sys.stderr)
    return path


if __name__ == "__main__":
    facts()
