# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.1.1",
#   "numpy",
#   "pint",
#   "pint-xarray",
#   "xarray",
# ]
# ///
"""Express a field as a percent of its normal (e.g. forecast rainfall / climatological mean)."""

from weather_skills_core import Dataset, UsageError, weather_skill
from weather_skills_core.decorator import INPUT_PATH_ATTR
from weather_skills_core.standard_utils import ensure_normalized_longitude
from weather_skills_core.units import AGGREGATION_PERIOD_ATTR, looks_like_precip_total, ureg

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.0"

# A percent is not the input quantity: these would label it as rainfall in mm.
_QUANTITY_ATTRS = ("standard_name", "GRIB_name", "short_name", "cell_methods", "units")


def _name(i, d):
    """'field (fc.zarr)': the core records each input's path as given on the command line."""
    role = ("field", "normal")[i]
    path = d.attrs.get(INPUT_PATH_ATTR)
    return f"{role} ({path})" if path else role


def _show_units(da):
    units = da.pint.units
    return "no units" if units is None else (format(units, "~") or "1")


def _seconds(period):
    # Core's registry stores magnitudes as arrays (unhashable): compare plain floats.
    return round(float(ureg.Quantity(str(period)).m_as("s")), 3)


@weather_skill(name="percent-of-normal", version=_SKILL_VERSION)
@weather_skill.argument(
    "-i",
    "--input",
    type=Dataset("any"),
    action="append",
    required=True,
    help="Pass twice: first the field (forecast or observed), then its normal (climatology mean).",
)
@weather_skill.argument(
    "--min-normal",
    help="Write NaN where the normal is below this ('1 mm', '0.5 mm day-1'; a bare number is "
    "in the field's units). Masks dry cells, where a tiny normal makes the percent explode.",
)
@weather_skill.argument("--variable", "-v", action="append")
def percent_of_normal(ds, min_normal, variable, **kwargs):
    """Express a field as a percent of its normal (e.g. forecast rainfall / climatological mean)."""
    import numpy as np
    import pint
    import pint_xarray
    import xarray as xr

    unit_errors = (
        pint.DimensionalityError,
        pint.OffsetUnitCalculusError,
        pint_xarray.errors.PintExceptionGroup,
    )
    if len(ds) != 2:
        raise UsageError(
            f"pass exactly two --input paths, the field then its normal (got {len(ds)})"
        )
    field, normal = (ensure_normalized_longitude(d) for d in ds)

    pool = [v for v in field.data_vars if v in normal.data_vars]
    vars_ = list(dict.fromkeys(variable)) if variable else pool
    if not vars_:
        raise UsageError(
            f"the inputs share no data variable ({_name(0, field)}: {list(field.data_vars)}; "
            f"{_name(1, normal)}: {list(normal.data_vars)}); rename one with edit-coords --rename"
        )
    for v in vars_:
        if v not in pool:
            lacking = ", ".join(_name(i, d) for i, d in enumerate((field, normal)) if v not in d)
            raise UsageError(f"--variable {v!r} is not in {lacking}")

    out = {}
    for v in vars_:
        a, b = field[v], normal[v]
        where = f"{v!r} ({_name(0, field)}: {_show_units(a)}; {_name(1, normal)}: {_show_units(b)})"

        only_a = [d for d in a.dims if d not in b.dims]
        only_b = [d for d in b.dims if d not in a.dims]
        if only_a and only_b:
            raise UsageError(
                f"{v!r}: the normal has dims {only_b} the field lacks, and the field has "
                f"{only_a} the normal lacks; broadcasting would pair every label with every "
                "other. Put both on the same axis first (e.g. step-to-time, or select the "
                "matching days of the climatology)"
            )

        periods = {
            str(x.attrs[AGGREGATION_PERIOD_ATTR]): x
            for x in (a, b)
            if x.attrs.get(AGGREGATION_PERIOD_ATTR)
        }
        if len({_seconds(p) for p in periods}) > 1 and any(
            looks_like_precip_total(x) for x in periods.values()
        ):
            raise UsageError(
                f"{v!r}: the field and normal are totals over different periods "
                f"({sorted(periods)}); total both over the same window first "
                "(accumulate or aggregate-temporal)"
            )

        ua, ub = a.pint.units, b.pint.units
        if (ua is None) != (ub is None):
            raise UsageError(
                f"{where}: one input has no units. Set them so the two can be compared "
                "(unit-convert, or check the step that made it)"
            )
        if ua is not None:
            if ua.dimensionality == "[temperature]":
                raise UsageError(
                    f"{where}: a percent of normal of an absolute temperature has no meaning "
                    "(0 °C is not 'no temperature'). Use difference for a temperature anomaly"
                )
            try:
                b = b.pint.to(ua)
            except unit_errors as exc:
                raise UsageError(
                    f"{where}: units are not comparable: {exc}. A rate (mm day-1) and a total "
                    "(mm) need convert-to-totals or accumulate first"
                ) from None
            a, b = a.pint.dequantify(), b.pint.dequantify()

        normal_vals = b.astype("float64")
        res = 100.0 * a.astype("float64") / normal_vals
        empty = [d for d in res.dims if res.sizes[d] == 0]
        if empty:
            raise UsageError(
                f"{v!r}: no overlapping {empty} labels between the field and the normal. "
                "Labels must match exactly: for lat/lon, put both on one grid with coarsen "
                "--reference-grid; for time, step-to-time a forecast and aggregate both the "
                "same way"
            )

        # A normal of 0 or less has no percent; a tiny one gives absurd ones if asked.
        keep = normal_vals > 0
        if min_normal is not None:
            try:
                floor = ureg.Quantity(str(min_normal).strip())
                if ua is not None and str(floor.units) != "dimensionless":
                    floor = floor.to(ua)
                floor = float(floor.magnitude)
            except unit_errors as exc:
                raise UsageError(
                    f"--min-normal {min_normal!r} is not in units comparable with {where}: {exc}"
                ) from None
            except Exception:  # noqa: BLE001 — pint raises several parse errors
                raise UsageError(
                    f"--min-normal {min_normal!r} is not a number or a quantity like '1 mm'"
                ) from None
            keep = keep & (normal_vals >= floor)
        res = res.where(keep & np.isfinite(res))

        attrs = {k: val for k, val in field[v].attrs.items() if k not in _QUANTITY_ATTRS}
        attrs["long_name"] = f"{field[v].attrs.get('long_name') or v} percent of normal"
        attrs["units"] = "%"
        res.attrs = attrs
        out[v] = res
    return xr.Dataset(out)


if __name__ == "__main__":
    percent_of_normal()
