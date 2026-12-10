# CHIRPS-GEFS v3 archive

CHIRPS3-GEFS is GEFS v12 bias-corrected to the CHIRPS3 distribution and
downscaled to daily with IMERG v7 Late. A 16-day forecast is issued every day.
The record is 2001-2019 (GEFS v12 reforecasts) and 2021 on; 2020 is missing
(`daily/global/2020/README.txt`). CHC readme:
<https://data.chc.ucsb.edu/products/CHIRPS-GEFS/v3/README.txt>.

The same tree is served at:

- FTP: `ftp://ftp.chc.ucsb.edu/products/CHIRPS-GEFS/v3/` (anonymous, from the FTP root)
- HTTPS: `https://data.chc.ucsb.edu/products/CHIRPS-GEFS/v3/`

There is no copy on the `sheerwater-public-datalake` GCS mirror.

## Files

GeoTIFF, float32, EPSG:4326, 0.05° cells, LZW or PackBits compressed, stored
in one-row strips (not tiled). Missing cells are `-9999` and no nodata tag is
set. Values are totals in mm over the file's window; anomalies are the total
minus the climatology of the same window.

| Region | Size | Origin (top-left) | Cells |
| --- | --- | --- | --- |
| `global` | 7200 × 2400 | 180W, 60N | 180W-180E, 60S-60N |
| `africa` | 1500 × 1600 | 20W, 40N | 20W-55E, 40S-40N |

Africa files hold the same cells and values as the global file.

## Layout

| `--product` | Path | Date in name | Anom | Africa |
| --- | --- | --- | --- | --- |
| `daily` | `daily/global/YYYY/MM/DD/c3g_YYYY.MM.DD.tif` (16 files) | valid day; folder = issue date | no | no |
| `5day` / `10day` / `15day` | `{05,10,15}_day/{global,africa}/{data,anom}/YYYY/c3g[_anom]_YYYY.MM.DD.tif` | issue date = first day | yes | yes |
| `16day` | `16_day/YYYY/MM/c3g_YYYY.MM.DD.tif` | issue date = first day | no | no |
| `pentad` | `pentad_lead_{0,1,2}/global/{data,anom}/c3g[_anom]_YYYY.MM.P.tif` | target pentad, P = 1-6 | yes | no |
| `dekad` | `dekad_lead_0/global/{data,anom}/`, `dekad_lead_0/africa/data/` `c3g[_anom]_YYYY.MM.D.tif` | target dekad, D = 1-3 | yes (global) | totals only |

Pentad files come only from forecasts issued on days 1, 6, 11, 16, 21, 26 and
dekad files from days 1, 11, 21. The lead is the number of periods between the
issue period and the target period: issued 2026-11-06, lead 0 is
`c3g_2026.11.2.tif` (6-10 Nov), lead 1 `c3g_2026.11.3.tif`, lead 2
`c3g_2026.11.4.tif`. The skill takes the issue date and lead and works out the
file name. Pentad 6 and dekad 3 run to the end of the month.

Ignored folders: `daily/global/created/` (run bookkeeping), `g5_format/` and
`africa/data/p1_deg/` (other formats), `latest_pngs/`, `logs/`.

## Transfer

Measured from Europe, December 2026:

| Read | Time per daily global file |
| --- | --- |
| FTP whole file (~64 MB) | ~13 s; 4 in parallel ~24 s |
| HTTPS whole file | ~8 s |
| HTTPS rows of a Kenya bbox (GDAL `/vsicurl/`) | ~4 s |

`--protocol https` lists folders with `urllib` and a certifi CA bundle: some
Windows trust stores hold an expired cross-signed root that fails the
Let's Encrypt chain with Python's default context.

## Probe-latest

Walks the folder listing of one product: `daily` takes the newest issue folder
holding all 16 leads; `5day`/`10day`/`15day`/`16day` take the newest file
name; `pentad`/`dekad` take the newest target period in the lead's folder and
step back `--lead` periods to the issue date.
