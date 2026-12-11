---
name: moisture-transport
description: "Compute vertically integrated moisture transport (eastward and northward IVT, kg m-1 s-1), total column water vapour and, optionally, moisture-flux divergence from specific humidity and winds on pressure levels. The column ends at the actual surface pressure, read from the input or derived from mean sea-level pressure, 2 m temperature and orography, so levels below the ground are not counted. Use for moisture-transport or precipitable-water maps and time series from forecasts or reanalysis, especially over high terrain."
license: MIT
compatibility: Requires Python 3.12 and uv.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/moisture_transport.py *)
metadata:
  catalog-group: transforms
---

# moisture-transport

Integrates `q`, `q·u` and `q·v` over pressure, `(1/g) ∫ f dp`, from the top level down to the surface.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/moisture_transport.py -i LEVELS.zarr [-i SURFACE.zarr ...] -o OUT.zarr \
  [--field NAME ...] [--surface auto|sp|msl|none] [--name ROLE=VAR ...]
```

### Arguments
- `--input`, `-i` — Zarr(s) holding humidity and winds on pressure levels (hPa or Pa) and the surface fields; repeat for separate files. Fields are matched on shared times, steps, members and cells.
- `--output`, `-o` — output Zarr.
- `--field` — output field, repeat for several: `viwve`, `viwvn`, `tcwv`, `ivt`, `vimd`, `sp`. Default: `viwve`, `viwvn`, `tcwv` and `ivt`, as far as the winds in the inputs allow.
- `--surface` — where the column ends. Default: `auto`, the surface pressure if the inputs have it, else one derived from `msl`, `t2m` and orography. `sp` and `msl` force one of the two; `none` integrates every level, including those below the ground.
- `--name` — `ROLE=VAR` for a variable the skill does not recognise; roles `q`, `u`, `v`, `sp`, `msl`, `t2m`, `orography`. Recognised by default: `q`/`specific_humidity`/`hus`, `u`/`wind_u`/`u_component_of_wind`/`ua`, `v`/`wind_v`/`v_component_of_wind`/`va`, `sp`/`surface_pressure`/`pressure_surface`/`ps`, `msl`/`mean_sea_level_pressure`/`pressure_reduced_to_mean_sea_level`, `t2m`/`2m_temperature`/`tas`, `z_sfc`/`geopotential_at_surface`/`orography`/`orog`.

### Output
Input dims minus the pressure dim (`time`, `step`, `number`, latitude, longitude are kept).

| Variable | Units | Meaning |
|---|---|---|
| `viwve` | kg m-1 s-1 | eastward integrated vapour transport (ERA5 `viwve`) |
| `viwvn` | kg m-1 s-1 | northward integrated vapour transport (ERA5 `viwvn`) |
| `tcwv` | kg m-2 | total column water vapour (= precipitable water in mm) |
| `ivt` | kg m-1 s-1 | transport magnitude, √(viwve² + viwvn²) |
| `vimd` | kg m-2 s-1 | divergence of (viwve, viwvn); positive is divergence, `-vimd × 86400` is convergence in mm day-1 |
| `sp` | Pa | the surface pressure the column ends at |

Attrs `moisture_transport_levels_hPa`, `moisture_transport_surface` and `moisture_transport_method` record the levels and surface used.

### Notes
- Without surface information the skill exits 2. Fetch `sp`, or `msl` + `t2m` + orography, together with the levels. `--surface none` doubles the column over the East African highlands.
- Units of `q` (e.g. g kg-1), winds, pressures, temperature (°C or K) and orography (m, or m2 s-2 geopotential) are converted from their `units` attrs.
- Surface fields must be on the humidity's grid (to 1e-6°); a constant orography field without time or step dims is fine.
- Levels with no data anywhere are dropped with a warning (ECMWF S2S has no humidity above 200 hPa). The air above the top level is not counted; use as many levels as the source has (37 for ERA5; 12 for SEAS5, 10–1000 hPa).
- Integrate first, then average in time (`aggregate-temporal`): the integral of the mean flux misses the transient eddy transport.
- `vimd` uses centred differences, one-sided at the box edges; fetch one cell wider than the area of interest.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/moisture_transport.py -i era5_q_u_v_sp_eafrica.zarr -o ivt_eafrica.zarr --field ivt --field viwve --field viwvn --field vimd
```
Writes hourly IVT, its components and moisture divergence over East Africa from ERA5 humidity, winds and surface pressure fetched with `arco-era5-fetch`.

## Details

For each layer between two levels the trapezoid of `f` is added if the layer is above the surface. In the layer that straddles the surface, `f` at the surface is interpolated linearly in pressure between the two levels (the upper value is held if the lower level is blank underground). Where the surface pressure exceeds the lowest level (often over the ocean, sp > 1000 hPa), the lowest value is held down to the surface.

The surface pressure derived from sea-level pressure inverts the hypsometric reduction: `sp = msl · exp(−Φs / (Rd · T̄))`, with `T̄ = t2m + 0.5 · 0.0065 K m-1 · Φs / g` and `Rd = 287.05 J kg-1 K-1`. It is used for products such as SEAS5 sub-daily data that have no surface pressure.

Checked on two ERA5 hours (October 1997, 1° over 40°S–40°N, 40°W–130°E) against ERA5's own model-level integrals:

| Levels, surface | TCWV bias, sp < 850 hPa | TCWV bias, East Africa | IVT bias, East Africa |
|---|---|---|---|
| 37 ERA5 levels, sp | +0.0% | +0.1% | +0.2% |
| 12 SEAS5 levels, sp | −1.3% | +0.4% | −0.8% |
| 12 SEAS5 levels, sp from msl | +0.3% | +0.8% | −0.6% |
| 12 SEAS5 levels, no cut-off | +131% | +15% | +2.3% |
| 5 levels 1000–500 hPa, no cut-off | +112% | +9% | −0.7% |

The derived surface pressure is within 1.2 hPa RMS of ERA5's. `vimd` from 1° finite differences correlates at about 0.7 with ERA5's spectral divergence of hourly fields; average it in time or space before reading small-scale detail.
