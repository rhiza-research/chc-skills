# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "cartopy>=0.23",
#   "cftime>=1.6",
#   "matplotlib>=3.8",
#   "numpy",
#   "pandas",
#   "pillow",
#   "xarray",
#   "zarr",
# ]
# ///
"""Weekly maps of the eastward (MJO) and westward filtered rainfall from tropical-wave-filter."""

from __future__ import annotations

from pathlib import Path

from weather_skills_core import Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

ROWS = ("raw", "mjo", "tight", "west")
DEFAULT_ROWS = ("mjo", "west")
# Brown (dry) to blue (wet); the first and last colours are the under / over extensions.
COLORS = (
    "#543005", "#8c510a", "#bf812d", "#dfc27d", "#f6e8c3", "#ffffff",
    "#c7e9c0", "#74c476", "#238b45", "#2171b5", "#08306b",
)  # fmt: skip
RAW_LEVELS = (-10, -6, -4, -2, -1, 1, 2, 4, 6, 10)  # mm day-1, weekly-mean unfiltered anomaly
FILTERED_LEVELS = (-4, -3, -2, -1, -0.5, 0.5, 1, 2, 3, 4)  # mm day-1
NET_LAT = 5.0  # the weekly net eastward variance uses 5S-5N, like the filter's check
# Figure layout, inches
PANEL_W, GAP_W, GAP_H = 3.0, 0.12, 0.4
LEFT, RIGHT, TOP, BOTTOM = 1.3, 0.2, 0.95, 1.75
ROW_LABELS = {
    "raw": "Unfiltered",
    "mjo": "Eastward: MJO band\nk 0-9, 20-100 d",
    "tight": "Eastward: tight band",
    "west": "Westward mirror\nk 1-9, 20-100 d",
}


def _parse_box(text, what):
    """N/W/S/E text, or the (N, W, S, E) tuple the decorator makes of --bbox."""
    try:
        parts = text if isinstance(text, (tuple, list)) else str(text).split("/")
        n, w, s, e = (float(v) for v in parts)
    except ValueError as exc:
        raise UsageError(f"{what} {text!r}: use N/W/S/E, e.g. 15/20/-15/80") from exc
    if n <= s:
        raise UsageError(f"{what} {text!r}: N must be north of S")
    return n, w, s, e


def _member(da, member):
    if member == "mean":
        return da.mean("number")
    number = 0 if member == "control" else int(member)
    if number not in da.number.values:
        raise UsageError(f"--member {member}: no ensemble member {number} in the input")
    return da.sel(number=number)


def _clip(da, box):
    """da on the map box; longitudes 0..360 unless the box crosses 0E."""
    import numpy as np

    n, w, s, e = box
    if w % 360 <= e % 360:
        lon, w, e = da.longitude % 360, w % 360, e % 360
    else:
        lon, w, e = (da.longitude + 180) % 360 - 180, (w + 180) % 360 - 180, (e + 180) % 360 - 180
    da = da.assign_coords(longitude=lon).sortby("longitude").sortby("latitude")
    lat = da.latitude.values
    out = da.sel(
        longitude=slice(w, e),
        latitude=lat[(lat >= s - 1e-6) & (lat <= n + 1e-6)],
    )
    if out.sizes["longitude"] == 0 or out.sizes["latitude"] == 0:
        raise UsageError(
            f"--bbox {n:g}/{w:g}/{s:g}/{e:g} holds no grid cells; the filter's grid covers "
            f"{float(np.min(lat)):g} to {float(np.max(lat)):g} degrees latitude"
        )
    return out


def _in_lons(lon, w, e):
    """Boolean mask of longitudes between w and e going east (either convention)."""
    lon, w, e = lon % 360, w % 360, e % 360
    return (lon >= w) & (lon <= e) if w <= e else (lon >= w) | (lon <= e)


def _tight_text(da):
    """'k 1-5, 30-96 d' from the tight-band field's attrs."""
    k = da.attrs.get("zonal_wavenumber", "").strip("()").replace(" ", "").split(",")
    p = da.attrs.get("period_days", "").strip("()").replace(" ", "").split(",")
    if len(k) == 2 and len(p) == 2:
        return f"k {k[0]}-{k[1]}, {float(p[0]):g}-{float(p[1]):g} d"
    return ""


def _net_eastward(mjo, west, lons):
    """Net eastward variance, (mm day-1)^2: cos(lat)-weighted mean square of eastward k 1-9
    (the MJO band minus its zonal mean, so `mjo` must hold every longitude) minus that of the
    westward field, over the 5S-5N rows, the days, any members, and the longitudes `lons`
    (a boolean mask), as tropical-wave-filter's check computes it."""
    import numpy as np

    near = (np.abs(mjo.latitude) <= NET_LAT + 1e-6).values
    east = mjo.isel(latitude=near)
    east = east - east.mean("longitude")
    west = west.isel(latitude=near)
    diff = (east**2 - west**2).isel(longitude=lons)
    return float(diff.weighted(np.cos(np.deg2rad(diff.latitude))).mean())


@weather_skill(name="plot-precip-mjo-maps", version=_SKILL_VERSION)
@weather_skill.argument(
    "-i",
    "--input",
    type=Dataset("any"),
    required=True,
    dest="ds",
    help="tropical-wave-filter precipitation output Zarr (--field precip).",
)
@weather_skill.argument(
    "--member",
    default="mean",
    help="mean (ensemble mean, default), control, or a member number.",
)
@weather_skill.argument(
    "--rows",
    action="append",
    choices=ROWS,
    default=None,
    help="Rows to draw, repeat for several: raw (unfiltered weekly anomaly), mjo (the eastward "
    "MJO band), tight (the tight band, from tropical-wave-filter --waves mjo_tight), west (the "
    "MJO band's westward mirror). Default: mjo and west, or tight for an input with only the "
    "tight band.",
)
@weather_skill.argument(
    "--weeks",
    type=int,
    default=4,
    help="Forecast weeks shown, from the first forecast day (default 4, or as many whole weeks "
    "as the forecast holds).",
)
@weather_skill.argument(
    "--weeks-before",
    type=int,
    default=0,
    help="Observed (IMERG) weeks shown before the forecast weeks (default 0).",
)
@weather_skill.argument(
    "--bbox",
    default="15/20/-15/80",
    help="Map area N/W/S/E (default 15/20/-15/80: East Africa and the western Indian Ocean; "
    "the map holds the input's latitudes, 15S-15N unless the filter ran with a larger --lat-max).",
)
@weather_skill.argument(
    "--highlight-box",
    default="5/34/-4.7/42",
    help="N/W/S/E box drawn on every map (default 5/34/-4.7/42, Kenya), or none.",
)
@weather_skill.argument(
    "--no-coastlines",
    action="store_true",
    help="Plain longitude/latitude axes without coastlines (no Natural Earth download).",
)
@weather_skill.argument("--title", default=None, help="Figure title (default: automatic).")
def plot_precip_mjo_maps(
    ds,
    member,
    rows,
    weeks,
    weeks_before,
    bbox,
    highlight_box,
    no_coastlines,
    title,
    output,
    **kwargs,
):
    """Draw weekly-mean maps of tropical-wave-filter output: the eastward MJO band above its
    westward mirror (and optionally the unfiltered anomaly), one column per week, with each
    week's net eastward variance against its IMERG normal. Similar east and west maps mean the
    rain is mostly standing, not an MJO."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    import pandas as pd
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from weather_skills_core.units import dequantify_dataset

    ds = dequantify_dataset(ds)
    has = {v for v in ("precip_mjo", "precip_mjo_tight") if v in ds.data_vars}
    if not has or "first_forecast_day" not in ds.attrs:
        raise UsageError(
            "input is not tropical-wave-filter precipitation output (no precip_mjo or "
            "precip_mjo_tight; run it with --field precip and --waves mjo and/or mjo_tight)"
        )
    if rows:
        rows = list(dict.fromkeys(rows))
    else:
        rows = list(DEFAULT_ROWS) if "precip_mjo" in has else ["tight"]
    for row, var, wave in (
        ("mjo", "precip_mjo", "mjo"),
        ("tight", "precip_mjo_tight", "mjo_tight"),
    ):
        if row in rows and var not in has:
            raise UsageError(
                f"--rows {row} needs {var}; run tropical-wave-filter with --waves {wave}"
            )
    if "west" in rows and "precip_mjo_westward" not in ds.data_vars:
        raise UsageError(
            "the input has no precip_mjo_westward (the full westward field); rerun "
            "tropical-wave-filter with a version that writes it, or pass --rows mjo / --rows raw"
        )
    if member not in ("mean", "control") and not member.lstrip("-").isdigit():
        raise UsageError(f"--member {member!r}: use mean, control or a member number")
    if weeks < 0 or weeks_before < 0 or weeks + weeks_before < 1:
        raise UsageError("--weeks and --weeks-before must be >= 0 and show at least one week")
    box = _parse_box(bbox, "--bbox")
    highlight = (
        None if highlight_box.lower() == "none" else _parse_box(highlight_box, "--highlight-box")
    )

    first = pd.Timestamp(ds.attrs["first_forecast_day"])
    times = pd.DatetimeIndex(ds.time.values)
    n_fc_weeks = int(np.asarray(ds.is_forecast.values).sum()) // 7
    weeks = min(weeks, n_fc_weeks)
    n_obs_weeks = int((times < first).sum()) // 7
    if weeks_before > n_obs_weeks:
        raise UsageError(
            f"--weeks-before {weeks_before}: the input holds only {n_obs_weeks} whole observed "
            "weeks (tropical-wave-filter --window-before sets this)"
        )
    if weeks + weeks_before < 1:
        raise UsageError("the forecast is shorter than one week; pass --weeks-before")
    starts = [first + pd.Timedelta(weeks=i) for i in range(-weeks_before, weeks)]

    variables = {
        "raw": "precip_anomaly",
        "mjo": "precip_mjo",
        "tight": "precip_mjo_tight",
        "west": "precip_mjo_westward",
    }
    fields = {}
    for r in rows:
        da = _clip(ds[variables[r]], box)
        da = da.sel(time=slice(starts[0], starts[-1] + pd.Timedelta(days=6)))
        fields[r] = (_member(da, member) if "number" in da.dims else da).load()

    proj = None
    if not no_coastlines:
        import cartopy.crs as ccrs

        proj = ccrs.PlateCarree()
    n_w, n_r = len(starts), len(rows)
    ref = fields[rows[0]]
    lon_span = float(ref.longitude.max() - ref.longitude.min()) + 1.5
    lat_span = float(ref.latitude.max() - ref.latitude.min()) + 1.5
    panel_h = max(0.8, PANEL_W * lat_span / lon_span)
    fig_w = LEFT + n_w * PANEL_W + (n_w - 1) * GAP_W + RIGHT
    fig_h = TOP + n_r * panel_h + (n_r - 1) * GAP_H + BOTTOM
    fig, axes = plt.subplots(
        n_r,
        n_w,
        figsize=(fig_w, fig_h),
        squeeze=False,
        subplot_kw={"projection": proj} if proj else {},
    )
    fig.subplots_adjust(
        left=LEFT / fig_w,
        right=1 - RIGHT / fig_w,
        top=1 - TOP / fig_h,
        bottom=BOTTOM / fig_h,
        wspace=GAP_W / PANEL_W,
        hspace=GAP_H / panel_h,
    )
    box_lons = _in_lons(ds.longitude.values, box[1], box[3])
    climate = None
    if "mjo_check_net_eastward" in ds.data_vars:
        climate = ds["mjo_check_net_eastward"].isel(longitude=box_lons).mean("longitude").values
    net_fields = net_daily = None
    if "mjo_check_net_eastward_daily_5s5n" in ds.data_vars:
        # the filter's own daily net eastward variance (tight band against its westward mirror)
        da = ds["mjo_check_net_eastward_daily_5s5n"].isel(longitude=box_lons)
        da = da.sel(time=slice(starts[0], starts[-1] + pd.Timedelta(days=6)))
        net_daily = (da if member == "mean" else _member(da, member)).load()
    elif "precip_mjo_westward" in ds.data_vars and "precip_mjo" in ds.data_vars:
        # older output: recompute from the MJO band and its westward mirror (k 1-9, 20-100 d);
        # every longitude of the 5S-5N rows: the zonal mean separates eastward k 0 from k 1-9
        period = slice(starts[0], starts[-1] + pd.Timedelta(days=6))
        near = (np.abs(ds.latitude) <= NET_LAT + 1e-6).values

        def band_rows(var):
            da = ds[var].isel(latitude=near).sel(time=period)
            return (da if member == "mean" else _member(da, member)).load()

        net_fields = (band_rows("precip_mjo"), band_rows("precip_mjo_westward"))
    normal = None
    if "mjo_check_net_eastward_normal_5s5n" in ds.data_vars:
        normal = ds["mjo_check_net_eastward_normal_5s5n"].isel(longitude=box_lons)

    def cmap_norm(levels):
        cmap = ListedColormap(COLORS[1:-1]).with_extremes(under=COLORS[0], over=COLORS[-1])
        return cmap, BoundaryNorm(levels, cmap.N)

    shading = {}
    for c, start in enumerate(starts):
        week = slice(start, start + pd.Timedelta(days=6))
        observed = start < first
        for r, row in enumerate(rows):
            ax = axes[r, c]
            f = fields[row].sel(time=week).mean("time")
            levels = RAW_LEVELS if row == "raw" else FILTERED_LEVELS
            cmap, norm = cmap_norm(levels)
            kw = {"transform": proj} if proj else {}
            shading[row == "raw"] = ax.pcolormesh(
                f.longitude, f.latitude, f.values, cmap=cmap, norm=norm, shading="nearest", **kw
            )
            if proj:
                ax.coastlines(resolution="50m", lw=0.5)
                ax.set_extent(
                    [
                        float(f.longitude.min()) - 0.75,
                        float(f.longitude.max()) + 0.75,
                        float(f.latitude.min()) - 0.75,
                        float(f.latitude.max()) + 0.75,
                    ],
                    crs=proj,
                )
            else:
                ax.set_xlim(float(f.longitude.min()) - 0.75, float(f.longitude.max()) + 0.75)
                ax.set_ylim(float(f.latitude.min()) - 0.75, float(f.latitude.max()) + 0.75)
                ax.set_aspect("equal")
                ax.tick_params(labelsize=7)
            if highlight is not None:
                hn, hw, hs, he = highlight
                if proj is None and float(f.longitude.max()) > 180:
                    hw, he = hw % 360, he % 360
                ax.plot([hw, he, he, hw, hw], [hs, hs, hn, hn, hs], "k-", lw=0.9, **kw)
            if r == 0:
                end = start + pd.Timedelta(days=6)
                kind = "observed" if observed else f"week {(start - first).days // 7 + 1}"
                ax.set_title(f"{kind}: {start:%d %b}-{end:%d %b}", fontsize=9)
            if c == 0:
                label = ROW_LABELS[row]
                if row == "tight":
                    label += "\n" + _tight_text(ds["precip_mjo_tight"])
                ax.text(-0.04, 0.5, label, transform=ax.transAxes, ha="right",
                        va="center", fontsize=8)  # fmt: skip
        if net_daily is not None or net_fields is not None:
            if net_daily is not None:
                net = float(net_daily.sel(time=week).mean())
            else:
                net = _net_eastward(*(f.sel(time=week) for f in net_fields), box_lons)
            label = f"net east {net:+.1f}"
            low = net <= 0
            if normal is not None:
                usual = float(normal.sel(time=week).mean())
                label += f" (normal {usual:+.1f})"
                low = net < usual
            axes[-1, c].text(
                0.5, -0.06, label, transform=axes[-1, c].transAxes,
                ha="center", va="top", fontsize=8.5, fontweight="bold" if low else "normal",
                color="#b2182b" if low else "k",
            )  # fmt: skip

    bars = [
        (shading[k], levels, label)
        for k, levels, label in (
            (True, RAW_LEVELS, "unfiltered weekly-mean anomaly (mm day$^{-1}$)"),
            (False, FILTERED_LEVELS, "filtered weekly-mean anomaly (mm day$^{-1}$)"),
        )
        if k in shading
    ]
    width = 0.36 if len(bars) == 2 else 0.5
    for i, (pc, levels, label) in enumerate(bars):
        left = 0.5 - width / 2 if len(bars) == 1 else (0.1 if i == 0 else 0.56)
        cax = fig.add_axes((left, 1.0 / fig_h, width, 0.14 / fig_h))
        fig.colorbar(pc, cax=cax, orientation="horizontal", extend="both", ticks=levels,
                     label=label)  # fmt: skip
    who_net = "mean over members" if member == "mean" else "this member"
    bands = (
        ds.attrs.get("tight_band", "the tight band") + " minus its westward mirror"
        if net_daily is not None
        else "eastward k 1-9 minus westward k 1-9"
    )
    note = (
        f"net east: 5S-5N mean square of {bands} over the map's "
        f"longitudes that week, {who_net}, (mm day$^{{-1}}$)$^2$; near 0 = weak or standing, "
        "below 0 = westward"
    )
    if normal is not None:
        note += "; red = below the IMERG normal for the calendar day (31-day running)"
    if climate is not None:
        fc = "n/a" if np.isnan(climate[1]) else f"{climate[1]:+.1f}"
        note += (
            f".\nThe filter's check over these longitudes: observed {climate[0]:+.1f}, forecast "
            f"{fc}, IMERG climate {climate[2]:+.1f}"
        )
    fig.text(0.5, 0.06 / fig_h, note + ".", ha="center", va="bottom", fontsize=8)
    who = {"mean": "ensemble mean", "control": "control"}.get(member, f"member {member}")
    fig.suptitle(
        title
        or "Weekly filtered rainfall, eastward (MJO) vs westward, forecast from "
        f"{ds.attrs.get('forecast_reference_time', first.date())} ({who})",
        fontsize=11,
    )

    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=110)
    plt.close(fig)
    return output


if __name__ == "__main__":
    plot_precip_mjo_maps()
