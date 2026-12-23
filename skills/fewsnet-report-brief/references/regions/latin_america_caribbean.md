# Region profile: Haiti and Latin America / Caribbean

## Haiti

FEWS NET path `latin-america-and-caribbean/haiti` (region id 514). Corpus: 24 issues; median 1–2 pages, ~380 words, 2 figures. Two issues in some months (`-0` suffix).
Layout: Key Messages with **sub-headed paragraphs** (each sub-heading is a finding: "Improved vegetation conditions following recent rainfall"), figures beside.
Seasons: Printemps / spring season (March–June), summer–fall / second season (August–November); hurricane season June–November; departments Grand'Anse, Sud, Nippes, Nord-Ouest, Artibonite, Centre.

| Fig | Product | Route |
| --- | --- | --- |
| 1 | NDVI as % of the 2003–2022 mean (dekad) | USGS WMS `evmod-eviirs-ndvi_camcar_dekad_pctm` |
| 2 | CHIRPS total rainfall anomaly (mm) last 30 days | Early Estimates `Recent_Rainfall/observed/moving_06pentad/haiti/pngs/` |
| opt | CHIRPS-GEFS 15-day | `CHIRPS-GEFS/v3/15_day/latest_pngs/c3g_{total,anom}_haiti.png` |
| opt | GFS weekly rainfall (CPC), NMME (CHC `NMME/Latest/C_America/`) | CPC ❓, CHC ✅ |
| opt | WRSI (`hsp1-corn-aprsep`, `hsp2-corn-augdec`) | USGS COG / WMS |

## Central America and northern South America (Spanish: "Monitoreo Estacional")

Path `es/america-latina-y-el-caribe/monitoreo-estacional/<mes>-<año>` (Spanish month names in the slug). Written in Spanish.
Seasons: Primera (May–Aug), Postrera / Segunda (Aug/Sep–Nov), Apante (Nov/Dec–Feb, Nicaragua/Honduras); Dry Corridor ("Corredor Seco");
Colombia and Venezuela (bimodal Andean seasons; Caroní basin hydropower); cold-front season from November (frost at altitude in Guatemala, wind).

| Fig | Product | Route |
| --- | --- | --- |
| 1 | % of rainfall last 30 days, Central America | Early Estimates `Recent_Rainfall/observed/moving_06pentad/central_america_and_caribbean/` |
| 2 | % of rainfall last 30 days, South America | `…/northern_latin_america/` |
| 3 | Rainfall anomaly forecast (mm) next week | CPC ❓ / CHIRPS-GEFS `c3g_anom_central_america_and_caribbean.png` |
| opt | WRSI corn (`cena1-corn-aprsep`, `cena2-corn-augdec`) | USGS |

Style notes (Spanish): "por debajo del promedio", "déficit de humedad", "temporada de Segunda", "granos básicos",
"(Figura N)", "Fuente:", "Cita recomendada:". The same rules as the English style guide apply.
