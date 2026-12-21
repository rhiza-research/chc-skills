# Cropland data used by cropland-fetch

## Licence and citation

The Global Synergy Cropland Map is published on Harvard Dataverse
([doi:10.7910/DVN/ZWSFAA](https://doi.org/10.7910/DVN/ZWSFAA), version 3) under
[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) (public domain): it may be copied,
redistributed and adapted without conditions. Cite it as:

> Lu, M., Wu, W., You, L., See, L., Fritz, S., Yu, Q., Wei, Y., Chen, D., Yang, P. and Xue, B.
> (2020). A cultivated planet in 2010 – Part 1: The global synergy cropland map. Earth System
> Science Data, 12, 1913–1928. https://doi.org/10.5194/essd-12-1913-2020

The hosted file holds the unmodified `Global-cropland-percentage-map.tif` values (float32 cropland
fraction, 0–1, nodata -3.4028230607370965e38 over the sea), only re-laid out as a Cloud-Optimized
GeoTIFF. Its embedded georeferencing matches the dataset's `Global-cropland-Geoinformation.tfw`
(15″ cells, upper-left corner 173.1125°W, 71.19167°N).

## Hosted file

The skill ships no copy of the map (no binary files in the skill folder: skill installers scan
every file as text). It reads
`https://storage.googleapis.com/africa-forecasting-data/cropland/global-synergy-cropland-2010.tif`,
the whole map as a Cloud-Optimized GeoTIFF (deflate, predictor 3, 512 × 512 tiles, no overviews,
~484 MB) in the public `africa-forecasting-data` bucket, fetching only the tiles a `--bbox`
touches. Built and uploaded with:

```python
from rasterio.shutil import copy

copy(
    "Global-cropland-percentage-map.tif",
    "cog/global-synergy-cropland-2010.tif",
    driver="COG",
    COMPRESS="DEFLATE",
    PREDICTOR="3",
    LEVEL="9",
    BLOCKSIZE="512",
    OVERVIEWS="NONE",
    BIGTIFF="IF_SAFER",
)
```

```bash
gcloud storage cp cog/global-synergy-cropland-2010.tif gs://africa-forecasting-data/cropland/
```

For offline work, download that file (or the original from Dataverse) once and pass it with
`--source-file` or `CROPLAND_FILE`.
