# LandScan data used by landscan-population-fetch

## Licence and attribution

LandScan Global is published by Oak Ridge National Laboratory under the
[Creative Commons Attribution 4.0 International License](https://creativecommons.org/licenses/by/4.0/).
It may be used, copied, redistributed and adapted, commercially or not, as long as the source is
clearly attributed. Cite it as:

> Lebakula, V., Nukavarapu, N., Gonzales, J., Reynolds, B., Martin, A., Basford, S., Sorokine, A.,
> Buck, W., Urban, M. (2026). LandScan Global 2026. Oak Ridge National Laboratory.
> https://doi.org/10.48690/LSG/0EXD-MK45

The hosted file holds unmodified LandScan counts (int32, nodata -2147483647 over the sea), only
re-laid out as a Cloud-Optimized GeoTIFF.

## Hosted file

The skill ships no copy of the raster (no binary files in the skill folder: skill installers scan
every file as text). It reads
`https://storage.googleapis.com/africa-forecasting-data/landscan/landscan-global-2026.tif`, the
whole `landscan-global-2026.tif` as a Cloud-Optimized GeoTIFF (deflate, predictor 2, 512 × 512
tiles, no overviews, ~88 MB) in the public `africa-forecasting-data` bucket, fetching only the
tiles a `--bbox` touches. Built and uploaded with:

```python
from rasterio.shutil import copy

copy(
    "landscan-global-2026.tif",
    "cog/landscan-global-2026.tif",
    driver="COG",
    COMPRESS="DEFLATE",
    PREDICTOR="2",
    LEVEL="9",
    BLOCKSIZE="512",
    OVERVIEWS="NONE",
)
```

```bash
gcloud storage cp cog/landscan-global-2026.tif gs://africa-forecasting-data/landscan/
```

For a new LandScan release, build and upload the new year's file the same way and update
`_REMOTE` and `_DOI` in `scripts/fetch.py`. For offline work, download the hosted file (or the
release zip from https://landscan.ornl.gov/) once and pass it with `--source-file` or
`LANDSCAN_FILE`.
