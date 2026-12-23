# Region profile: Afghanistan (Central Asia)

FEWS NET path `asia/afghanistan` (region id 511). Corpus: 32 issues; median 7 pages, 6 figures, ~1300 words.
Layout: Key Messages (bullets) → Update on Seasonal Progress → Forecast; **one figure per page**, each with a colour-legend sentence.

## Season

Wet season **October to May**, mostly snow at altitude; winter wheat planted Oct–Dec (irrigated and rainfed), spring wheat Mar–Apr,
harvest May–Aug. Snowmelt feeds irrigation and spring flooding risk. El Niño raises the chance of above-average wet-season precipitation; La Niña the opposite.

## Figure set and recipes

| Fig | Product (caption count in corpus) | Published route | Data route |
| --- | --- | --- | --- |
| 1 | CHIRPS seasonal precipitation % of average from 1 Oct (≈13) | Early Estimates `Seasonal_Rainfall/observed/asia_central_and_south/oct_to_may/pngs/POA_Current.png` | `chirps-fetch` → `early-estimate` |
| 2 | C3S multi-system seasonal precipitation tercile probabilities (~20) | ❓ C3S charts | *new* `c3s-seasonal-fetch` |
| 3 | CHIRPS forecasted % of average (season to date + CHIRPS-GEFS) | Early Estimates `Seasonal_Rainfall/with_forecast/asia_central_and_south/oct_to_may/` | `early-estimate` with forecast |
| 4 | C3S seasonal 2 m temperature tercile probabilities (~20) | ❓ | *new* `c3s-seasonal-fetch` |
| 5 | Seasonal snow water volume per basin (Kabul, Helmand, …) vs last year and average (~20) | ✅ USGS EWX Middle East basin time series | *new* `usgs-fews-fetch` (SWE + zonal time series) |
| 6 | Snow water equivalent anomaly (mm) map (~11) | ✅ USGS COG `fldas-swe_asia_day_anom` | *new* `usgs-fews-fetch` |
| opt | ECMWF weekly mean precipitation forecasts (~9) | ❓ ECMWF charts | `ecmwf-fetch` |
| opt | eVIIRS NDVI anomaly in irrigated / rainfed areas | ❓ | NDVI (asia) + cropland mask |

## Standard sentences

- Legend sentence under every percent-of-average map: name the colour ranges for above-average and below-average precipitation with the class bounds from the map legend, in your own words.
- Tercile legend: say which colours show the chance of below-normal (lower tercile) and above-normal (upper tercile) precipitation.
- Snow paragraph: basin SWV compared with last year and the historical average; implications for irrigation water and spring flooding.
