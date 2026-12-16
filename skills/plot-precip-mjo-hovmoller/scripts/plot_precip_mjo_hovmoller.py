# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.0",
#   "cftime>=1.6",
#   "matplotlib>=3.8",
#   "numpy",
#   "pandas",
#   "pillow",
#   "xarray",
#   "zarr",
# ]
# ///
"""Unfiltered vs MJO-filtered precipitation Hovmoller from tropical-wave-filter output."""

from __future__ import annotations

from pathlib import Path

from weather_skills_core import Dataset, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.1"

LAT = 5.0  # the band tropical-wave-filter's check fields use
PANELS = ("raw", "mjo", "tight", "west", "net")
DEFAULT_PANELS = ("raw", "mjo", "west", "net")
# Brown (dry) to blue (wet); the first and last colours are the under / over extensions.
COLORS = (
    "#543005", "#8c510a", "#bf812d", "#dfc27d", "#f6e8c3", "#ffffff",
    "#c7e9c0", "#74c476", "#238b45", "#2171b5", "#08306b",
)  # fmt: skip
RAW_LEVELS = (-10, -6, -4, -2, -1, 1, 2, 4, 6, 10)  # mm day-1
FILTERED_LEVELS = (-4, -3, -2, -1, -0.5, 0.5, 1, 2, 3, 4)  # mm day-1
CONTOUR_LEVELS = (0.5, 1, 2, 3, 4, 5)  # MJO-filtered contours on the unfiltered panel
NET_CONTOUR_LEVELS = (1, 2, 3)  # sparser on the net panel
# Blue (less eastward than normal) to red (more eastward than normal), with under / over.
NET_COLORS = (
    "#053061", "#2166ac", "#4393c3", "#92c5de", "#d1e5f0", "#f7f7f7",
    "#fddbc7", "#f4a582", "#d6604d", "#b2182b", "#67001f",
)  # fmt: skip
NET_LEVELS = (-4, -3, -2, -1, -0.5, 0.5, 1, 2, 3, 4)  # (mm day-1)^2, sized for the tight-band check
REGIONS = {"Indian Ocean": (60, 90)}


def _band_mean(da):
    import numpy as np

    band = da.sel(latitude=da.latitude[np.abs(da.latitude) <= LAT + 1e-6])
    return band.weighted(np.cos(np.deg2rad(band.latitude))).mean("latitude")


def _member(da, member):
    if member == "mean":
        return da.mean("number")
    number = 0 if member == "control" else int(member)
    if number not in da.number.values:
        raise UsageError(f"--member {member}: no ensemble member {number} in the input")
    return da.sel(number=number)


def _lon_0_360(x):
    return x.assign_coords(longitude=x.longitude % 360).sortby("longitude")


def _colormap(levels, colors=COLORS):
    from matplotlib.colors import BoundaryNorm, ListedColormap

    cmap = ListedColormap(colors[1:-1]).with_extremes(under=colors[0], over=colors[-1])
    return cmap, BoundaryNorm(levels, cmap.N)


def _check_text(ds, regions):
    """Per region a (heading, parts) pair: the MJO check values, observed / forecast (IMERG
    climate)."""
    import numpy as np

    if "mjo_check_net_eastward" not in ds.data_vars:
        return []
    lines = []
    lon = ds.longitude.values % 360
    for name, (w, e) in regions.items():
        sel = (
            (lon >= w % 360) & (lon <= e % 360)
            if w % 360 <= e % 360
            else ((lon >= w % 360) | (lon <= e % 360))
        )
        if not sel.any():
            continue
        parts = []
        for var, label, fmt in (
            ("mjo_check_net_eastward", "net eastward", "+.2f"),
            ("mjo_check_propagating_share", "propagating share", "+.2f"),
            ("mjo_check_tight_ratio", "tight/MJO", ".2f"),
            ("mjo_check_k0_share", "k=0 share", ".2f"),
        ):
            v = ds[var].isel(longitude=sel).mean("longitude").values
            fc = "n/a" if np.isnan(v[1]) else format(v[1], fmt)
            parts.append(f"{label} {v[0]:{fmt}} obs / {fc} fc ({v[2]:{fmt}} clim)")
        lines.append((f"MJO check, {name} {w:g}-{e:g}E:", parts))
    return lines


def _wrap_check(lines, width):
    """Pack each region's parts onto lines of at most `width` characters, indented under the
    region name, so the note never runs off the figure edge."""
    out = []
    for head, parts in lines:
        cur, sep = head, " "
        for part in parts:
            if len(f"{cur}{sep}{part}") > width:
                out.append(cur.rstrip(";"))
                cur, sep = "   ", " "
            cur, sep = f"{cur}{sep}{part};", "  "
        out.append(cur.rstrip(";"))
    return out


@weather_skill(name="plot-precip-mjo-hovmoller", version=_SKILL_VERSION)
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
    "--panels",
    action="append",
    choices=PANELS,
    default=None,
    help="Panels to draw, repeat for several: raw (unfiltered, with MJO contours), mjo (the MJO "
    "band), tight (the stricter band), west (the westward mirror of the MJO band), net (net "
    "eastward variance minus its IMERG normal, with MJO contours). Default: raw, mjo, west and "
    "net, those the input holds.",
)
@weather_skill.argument(
    "--smooth-days",
    type=int,
    default=5,
    help="Centred running mean applied to the unfiltered panel, in days (default 5; 1 = none).",
)
@weather_skill.argument(
    "--weeks-before",
    type=int,
    default=12,
    help="Observed weeks shown before the forecast (default 12, or what the input holds).",
)
@weather_skill.argument(
    "--weeks-after",
    type=int,
    default=None,
    help="Forecast weeks shown (default: the whole forecast).",
)
@weather_skill.argument(
    "--highlight-lon",
    default="33/42",
    help="W/E longitudes boxed on every panel and summarised under the figure (default 33/42, "
    "Kenya), or none.",
)
@weather_skill.argument(
    "--highlight-label", default="Kenya", help="Label over the boxed longitudes (default Kenya)."
)
@weather_skill.argument("--title", default=None, help="Figure title (default: automatic).")
def plot_precip_mjo_hovmoller(
    ds,
    member,
    panels,
    smooth_days,
    weeks_before,
    weeks_after,
    highlight_lon,
    highlight_label,
    title,
    output,
    **kwargs,
):
    """Draw unfiltered and MJO-filtered 5S-5N precipitation side by side (time-longitude), with
    the westward, tight-band and net-eastward-variance panels from tropical-wave-filter's MJO
    check."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import pandas as pd
    from matplotlib.transforms import blended_transform_factory
    from weather_skills_core.units import dequantify_dataset

    ds = dequantify_dataset(ds)
    if "precip_mjo" not in ds.data_vars or "first_forecast_day" not in ds.attrs:
        raise UsageError(
            "input is not tropical-wave-filter precipitation output (no precip_mjo variable; run it with --field precip and the mjo wave)"
        )
    # The westward field covers every latitude in newer tropical-wave-filter output; outputs
    # written by the first version of the MJO check hold only its 5S-5N mean.
    west_var = next(
        (v for v in ("precip_mjo_westward", "precip_mjo_westward_5s5n") if v in ds.data_vars),
        "precip_mjo_westward",
    )
    need = {
        "tight": "precip_mjo_tight_5s5n",
        "west": west_var,
        "net": "mjo_check_net_eastward_5s5n",
    }
    if panels:
        panels = list(dict.fromkeys(panels))
    else:
        panels = [p for p in DEFAULT_PANELS if p not in need or need[p] in ds.data_vars]
    for p in panels:
        if p in need and need[p] not in ds.data_vars:
            raise UsageError(
                f"--panels {p}: the input has no {need[p]}; rerun tropical-wave-filter (its MJO "
                "check writes it) or leave the panel out"
            )
    if member not in ("mean", "control") and not member.lstrip("-").isdigit():
        raise UsageError(f"--member {member!r}: use mean, control or a member number")
    if smooth_days < 1 or weeks_before < 1 or (weeks_after is not None and weeks_after < 1):
        raise UsageError("--smooth-days, --weeks-before and --weeks-after must be at least 1")
    highlight = None
    if highlight_lon.lower() != "none":
        try:
            west, east = (float(v) for v in highlight_lon.split("/"))
        except ValueError as exc:
            raise UsageError(f"--highlight-lon {highlight_lon!r}: use W/E, e.g. 33/42") from exc
        highlight = ((west, east), highlight_label)

    first = pd.Timestamp(ds.attrs["first_forecast_day"])
    start = first - pd.Timedelta(weeks=weeks_before)
    end = None if weeks_after is None else first + pd.Timedelta(weeks=weeks_after, days=-1)
    window = slice(start, end)

    def hov(var, band=True):
        da = ds[var].sel(time=window)
        da = _member(da, member) if "number" in da.dims else da
        return _lon_0_360((_band_mean(da) if band else da).load())

    raw = hov("precip_anomaly")
    if smooth_days > 1:
        raw = raw.rolling(time=smooth_days, center=True, min_periods=1).mean()
    fields = {
        "raw": raw,
        "mjo": hov("precip_mjo"),
        "tight": hov("precip_mjo_tight_5s5n", band=False) if "tight" in panels else None,
        "west": hov(west_var, band="latitude" in ds[west_var].dims) if "west" in panels else None,
    }
    if "net" in panels:
        net = hov("mjo_check_net_eastward_5s5n", band=False)
        normal_var = "mjo_check_net_eastward_normal_5s5n"
        if normal_var in ds.data_vars:
            net = net - hov(normal_var, band=False)
        fields["net"] = net
    mjo_attrs = ds["precip_mjo"].attrs
    titles = {
        "raw": f"Unfiltered ({smooth_days}-day mean)\ncontours: MJO band"
        if smooth_days > 1
        else "Unfiltered\ncontours: MJO band",
        "mjo": "MJO band\neastward k {}, {} days".format(
            *(
                "-".join(str(mjo_attrs.get(key, default)).strip("()").replace(" ", "").split(","))
                for key, default in (("zonal_wavenumber", "(0, 9)"), ("period_days", "(20, 100)"))
            )
        ),
        "tight": f"Tight band\n{ds.attrs.get('tight_band', '')}",
        "west": "Westward mirror\nwestward k 1-9, 20-100 days",
        "net": "Net eastward variance minus normal\n(31-day running, grey = one-sided;\n"
        "contours: MJO band)",
    }

    fig, axes = plt.subplots(
        1, len(panels), figsize=(4.2 * len(panels) + 0.8, 9), sharey=True, squeeze=False
    )
    axes = axes[0]
    raw_cmap, raw_norm = _colormap(RAW_LEVELS)
    flt_cmap, flt_norm = _colormap(FILTERED_LEVELS)
    net_cmap, net_norm = _colormap(NET_LEVELS, NET_COLORS)
    kinds = {"raw": "raw", "net": "net"}
    pcs = {}
    for ax, p in zip(axes, panels, strict=True):
        f = fields[p]
        kind = kinds.get(p, "filtered")
        cmap, norm = {
            "raw": (raw_cmap, raw_norm),
            "net": (net_cmap, net_norm),
            "filtered": (flt_cmap, flt_norm),
        }[kind]
        pcs[kind] = ax.pcolormesh(
            f.longitude, f.time, f.values, cmap=cmap, norm=norm, shading="nearest"
        )
        if p in ("raw", "net"):
            m = fields["mjo"]
            levels = CONTOUR_LEVELS if p == "raw" else NET_CONTOUR_LEVELS
            ax.contour(m.longitude, m.time, m.values, levels=levels, colors="k", linewidths=0.8)
            ax.contour(
                m.longitude,
                m.time,
                m.values,
                levels=[-v for v in levels[::-1]],
                colors="#b2182b" if p == "raw" else "k",
                linewidths=0.8,
                linestyles="--",
            )
        if p == "net":
            # grey where the running window is one-sided (the ends of the filter's record)
            attrs = ds["mjo_check_net_eastward_5s5n"].attrs
            t0, t1 = f.time.values[0], f.time.values[-1]
            for key, at_start in (("first_centred_day", True), ("last_centred_day", False)):
                if key in attrs:
                    day = pd.Timestamp(attrs[key]).to_datetime64()
                    a, b = (t0, day) if at_start else (day, t1)
                    if a < b:
                        ax.axhspan(a, b, color="0.5", alpha=0.3, lw=0, zorder=4)
        ax.axhline(first, color="k", lw=1.5)
        ax.text(
            150,
            first,
            "Begin forecast",
            ha="center",
            va="bottom",
            fontsize=8,
            bbox={"facecolor": "white", "edgecolor": "none", "pad": 1},
        )
        if highlight is not None:
            (w, e), label = highlight
            ax.axvspan(w % 360, e % 360, facecolor="none", edgecolor="k", lw=1.3, zorder=5)
            if label:
                ax.text(
                    (w % 360 + e % 360) / 2,
                    1.003,
                    label,
                    ha="center",
                    va="bottom",
                    fontsize=7,
                    transform=blended_transform_factory(ax.transData, ax.transAxes),
                )
        ax.set_xlim(0, 360)
        ax.set_xticks(range(0, 361, 60))
        ax.set_xticklabels(["0", "60E", "120E", "180", "120W", "60W", "0"], fontsize=8)
        ax.set_title(titles[p], fontsize=9, pad=12)
        ax.set_ylim(f.time.values[-1], f.time.values[0])
    axes[0].yaxis.set_major_formatter(matplotlib.dates.DateFormatter("%d %b"))
    regions = dict(REGIONS)
    if highlight is not None:
        (w, e), label = highlight
        regions = {label or f"{w:g}-{e:g}E": (w, e), **regions}
    fig_w, fig_h = fig.get_size_inches()
    note_pt = 8
    # monospace glyphs are about 0.6 em wide; keep a small margin on each side
    width = int(0.96 * fig_w * 72 / (0.6 * note_pt))
    note = _wrap_check(_check_text(ds, regions), width)
    line_h = 1.25 * note_pt / 72 / fig_h  # one note line in figure fraction
    bottom = 0.17 + (len(note) * line_h + 0.012 if note else 0)
    fig.subplots_adjust(left=0.07, right=0.98, top=0.86, bottom=bottom, wspace=0.08)
    bars = [(pcs[k], levels, label) for k, levels, label in (
        ("raw", RAW_LEVELS, "unfiltered anomaly (mm day$^{-1}$)"),
        ("filtered", FILTERED_LEVELS, "filtered anomaly (mm day$^{-1}$)"),
        ("net", NET_LEVELS, ("net eastward variance minus normal ((mm day$^{-1}$)$^2$)\n"
                             "red = more eastward than normal")),
    ) if k in pcs]  # fmt: skip
    slot = 0.9 / len(bars)
    width = min(0.5, slot - 0.06)
    for i, (pc, levels, label) in enumerate(bars):
        left = 0.05 + slot * i + (slot - width) / 2
        cax = fig.add_axes((left, bottom - 0.095, width, 0.018))
        fig.colorbar(
            pc, cax=cax, orientation="horizontal", extend="both", ticks=levels, label=label
        )
    if note:
        fig.text(
            0.5,
            0.008,
            "\n".join(note),
            ha="center",
            multialignment="left",
            va="bottom",
            fontsize=note_pt,
            family="monospace",
        )
    who = {"mean": "ensemble mean", "control": "control"}.get(member, f"member {member}")
    fig.suptitle(
        title
        or f"Precipitation {LAT:g}S-{LAT:g}N, IMERG before the line, forecast from "
        f"{ds.attrs.get('forecast_reference_time', first.date())} ({who})",
        fontsize=11,
    )

    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=110)
    plt.close(fig)
    return output


if __name__ == "__main__":
    plot_precip_mjo_hovmoller()
