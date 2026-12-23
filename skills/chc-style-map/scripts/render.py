# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.2",
#   "cartopy>=0.24",
#   "matplotlib>=3.9",
#   "numpy",
#   "xarray",
#   "zarr>=3",
# ]
# ///
"""Draw one field of a weather-skills Zarr as a CHC-style map PNG (CHIRPS / CHIRPS-GEFS / Early Estimates look)."""

from __future__ import annotations

import sys
from pathlib import Path

from weather_skills_core import Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.0"

# CHC class palettes, copied from chc-plot-theme data/chc_palettes.json (same classes as CHC's own maps).
PALETTES = {
    "chc_ppt_total": {
        "colors": [
            "#ffffff",
            "#ffffff",
            "#c8ffbe",
            "#78f573",
            "#1eb41e",
            "#b4f0fa",
            "#50a5f5",
            "#1e6eeb",
            "#dcdcff",
            "#a08cff",
            "#7060dc",
            "#fffaaa",
            "#ffa000",
            "#ff1400",
            "#a50000",
            "#e68c8c",
            "#ffe6e6",
        ],
        "bounds": [0, 2, 5, 10, 25, 50, 75, 100, 150, 200, 300, 500, 750, 1000, 1500, 2500],
    },
    "chc_precip_anom_season": {
        "colors": [
            "#c00000",
            "#ff3200",
            "#ffa000",
            "#ffe878",
            "#785046",
            "#b48c82",
            "#f0dcd2",
            "#ffffff",
            "#c8ffbe",
            "#78f573",
            "#1eb41e",
            "#96d2fa",
            "#2882f0",
            "#dcdcff",
            "#8070eb",
        ],
        "bounds": [-500, -300, -200, -100, -50, -25, -10, 10, 25, 50, 100, 200, 300, 500],
    },
    "chc_precip_anom_month": {
        "colors": [
            "#c00000",
            "#ff3200",
            "#ffa000",
            "#ffe878",
            "#785046",
            "#b48c82",
            "#f0dcd2",
            "#ffffff",
            "#c8ffbe",
            "#78f573",
            "#1eb41e",
            "#96d2fa",
            "#2882f0",
            "#dcdcff",
            "#8070eb",
        ],
        "bounds": [-300, -200, -100, -50, -25, -10, -5, 5, 10, 25, 50, 100, 200, 300],
    },
    # USGS/EROS soil moisture percent of normal (FLDAS-based maps), ColorBrewer RdBu, sampled from a USGS legend.
    "usgs_sm_pct": {
        "colors": [
            "#b63b23",
            "#d6604d",
            "#f4a582",
            "#fddbc7",
            "#e7e7e7",
            "#d1e5f0",
            "#92c5de",
            "#4393c3",
            "#2166ac",
        ],
        "bounds": [50, 65, 80, 95, 105, 120, 135, 150],
    },
    # Temperature anomaly in °C (LST, Tmax): ColorBrewer RdBu reversed, near normal ±1 white.
    # Not copied from a published USGS or CHC legend (USGS publishes no LST anomaly maps).
    "temp_anom": {
        "colors": [
            "#053061",
            "#2166ac",
            "#4393c3",
            "#92c5de",
            "#d1e5f0",
            "#ffffff",
            "#fddbc7",
            "#f4a582",
            "#d6604d",
            "#b2182b",
            "#67001f",
        ],
        "bounds": [-8, -6, -4, -2, -1, 1, 2, 4, 6, 8],
    },
    "chc_ppt_poa": {
        "colors": [
            "#e1beb4",
            "#c00000",
            "#ff3200",
            "#ffa000",
            "#ffe878",
            "#ffffff",
            "#c8ffbe",
            "#78f573",
            "#1eb41e",
            "#96d2fa",
            "#2882f0",
        ],
        "bounds": [30, 45, 60, 75, 90, 110, 125, 150, 200, 300],
    },
}


def _class_norm(pal):
    """Colours as under + classes + over; return (cmap, norm, bounds) with equal-width colorbar bands."""
    import matplotlib.colors as mcolors

    colors, bounds = pal["colors"], pal["bounds"]
    n_cls = len(bounds) - 1
    if len(colors) == n_cls + 2:
        under, mid, over = colors[0], colors[1:-1], colors[-1]
    elif len(colors) == n_cls:
        under, mid, over = colors[0], colors, colors[-1]
    else:
        raise UsageError(f"palette has {len(colors)} colours for {len(bounds)} bounds")
    cmap = mcolors.ListedColormap(mid)
    cmap.set_under(under)
    cmap.set_over(over)
    return cmap, mcolors.BoundaryNorm(bounds, n_cls), bounds


@weather_skill(name="chc-style-map", version=_SKILL_VERSION)
@weather_skill.argument(
    "--input",
    "-i",
    type=Dataset("spatial"),
    required=True,
    dest="ds",
    help="Input Zarr (lat/lon grid).",
)
@weather_skill.argument(
    "--var",
    required=True,
    help="Data variable to draw (reduced to 2-D: extra size-1 dims dropped).",
)
@weather_skill.argument(
    "--palette", choices=list(PALETTES), required=True, help="CHC class palette."
)
@weather_skill.argument(
    "--title", required=True, help="Title, e.g. 'CHIRPS3-GEFS 15-Day Total Rainfall (mm)'."
)
@weather_skill.argument("--period", help="Subtitle text after 'Period: ', e.g. 'Dec 12-26 2026'.")
@weather_skill.argument("--bbox", help="Map window N/W/S/E. Default: the grid's extent.")
@weather_skill.argument(
    "--note", help="Red note on the map (e.g. 'PRELIMINARY DATA FOR Dec 01-05'), lower right."
)
@weather_skill.argument(
    "--admin", choices=["0", "1"], default="1", help="1 adds grey admin-1 lines. Default: 1."
)
def render(ds, var, palette, title, period, bbox, note, admin, output, **kwargs):
    """Draw one field of a weather-skills Zarr as a CHC-style map PNG (CHIRPS / CHIRPS-GEFS / Early Estimates look)."""
    import cartopy.crs as ccrs
    import cartopy.feature as cfeature
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    if var not in ds:
        raise UsageError(
            f"--var {var} not in the input; it has {', '.join(map(str, ds.data_vars))}."
        )
    da = ds[var].squeeze(drop=True)
    lat = next((n for n in ("latitude", "lat") if n in da.dims), None)
    lon = next((n for n in ("longitude", "lon") if n in da.dims), None)
    if lat is None or lon is None or da.ndim != 2:
        raise UsageError(
            f"--var {var} must be a 2-D lat/lon field after dropping size-1 dims; dims are {da.dims}."
        )
    if bbox is not None:
        north, west, south, east = bbox
    else:
        north, south = float(da[lat].max()), float(da[lat].min())
        west, east = float(da[lon].min()), float(da[lon].max())

    cmap, norm, bounds = _class_norm(PALETTES[palette])
    aspect = (north - south) / (east - west)
    map_w = 6.8 * 0.9
    fig_h = (map_w * aspect + 1.25) / 1.0
    fig = plt.figure(figsize=(6.8, fig_h), dpi=200)
    bottom = 0.75 / fig_h
    ax = fig.add_axes([0.07, bottom, 0.9, map_w * aspect / fig_h], projection=ccrs.PlateCarree())
    ax.set_extent([west, east, south, north], crs=ccrs.PlateCarree())
    vals = np.ma.masked_invalid(da.transpose(lat, lon).values)
    ax.pcolormesh(
        da[lon], da[lat], vals, cmap=cmap, norm=norm, shading="auto", transform=ccrs.PlateCarree()
    )
    if admin == "1":
        ax.add_feature(
            cfeature.STATES.with_scale("10m"), edgecolor="#808080", linewidth=0.5, facecolor="none"
        )
    ax.add_feature(cfeature.BORDERS.with_scale("10m"), edgecolor="black", linewidth=1.3)
    ax.add_feature(cfeature.COASTLINE.with_scale("10m"), edgecolor="black", linewidth=0.9)
    for s in ax.spines.values():
        s.set_linewidth(2)
    gl = ax.gridlines(
        draw_labels=True, linewidth=0, xlocs=range(-180, 181, 5), ylocs=range(-90, 91, 5)
    )
    gl.top_labels = gl.right_labels = False
    gl.xformatter = matplotlib.ticker.FuncFormatter(
        lambda v, _: f"{abs(v):g}$^o${'E' if v >= 0 else 'W'}"
    )
    gl.yformatter = matplotlib.ticker.FuncFormatter(
        lambda v, _: f"{abs(v):g}$^o${'N' if v >= 0 else 'S'}"
    )
    fig.text(0.52, 1 - 0.22 / fig_h, title, ha="center", va="center", fontsize=15)
    if period:
        fig.text(0.52, 1 - 0.42 / fig_h, f"Period: {period}", ha="center", va="center", fontsize=11)
    if note:
        head, _, tail = note.partition("\n")
        ax.text(
            0.83,
            0.28,
            head,
            color="red",
            fontsize=10,
            fontweight="bold",
            ha="center",
            transform=ax.transAxes,
        )
        if tail:
            ax.text(0.83, 0.25, tail, color="red", fontsize=9, ha="center", transform=ax.transAxes)

    # Colorbar: one equal-width band per class, bound labels between bands; under/over as end bands.
    import matplotlib.colors as mcolors

    cax = fig.add_axes([0.07, 0.22 / fig_h, 0.9, 0.17 / fig_h])
    pal = PALETTES[palette]
    colors = (
        pal["colors"]
        if len(pal["colors"]) == len(bounds) + 1
        else [cmap.get_under(), *pal["colors"], cmap.get_over()]
    )
    labels = [f"{b:g}" for b in bounds]
    if bounds[0] == 0 and len(colors) == len(bounds) + 1 and colors[0] == colors[1]:
        # Rainfall totals: nothing falls under 0, so CHC draws no separate under band or 0 label.
        colors, labels = colors[1:], labels[1:]
    for i, c in enumerate(colors):
        cax.add_patch(
            plt.Rectangle(
                (i, 0), 1, 1, facecolor=mcolors.to_hex(c), edgecolor="black", linewidth=0.8
            )
        )
    cax.set_xlim(0, len(colors))
    cax.set_ylim(0, 1)
    cax.set_yticks([])
    cax.set_xticks(range(1, len(colors)))
    cax.set_xticklabels(labels, fontsize=9)
    cax.tick_params(length=0)
    for s in cax.spines.values():
        s.set_linewidth(1.5)
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=200)
    plt.close(fig)
    print(f"drew {var} on {palette}, window {north}/{west}/{south}/{east}", file=sys.stderr)
    return out


if __name__ == "__main__":
    render()
