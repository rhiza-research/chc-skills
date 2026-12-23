---
name: cpc-nmme-figure-fetch
description: "Download a NOAA Climate Prediction Center international NMME forecast map as a PNG: the multi-model or a single model's ensemble-mean precipitation or 2 m temperature anomaly, standardized anomaly, or tercile probabilities, for a month or 3-month season, by region (Africa, Central America, Central Asia, East Asia, global, Maritime Continent, South America, South Asia) and initial-conditions month. Use when a seasonal report or outlook needs the CPC NMME figure; for NMME data use a data fetcher."
license: MIT
compatibility: Requires Python 3.12 and uv. Reads https://www.cpc.ncep.noaa.gov (public).
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py *)
metadata:
  catalog-group: fetchers
---

# cpc-nmme-figure-fetch

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --region africa --var prec --kind anom --ic 2026-12 --lead 1 -o nmme_jan.png
uv run ${CLAUDE_SKILL_DIR}/scripts/fetch.py --region camerica --var prec --kind prob --seasonal -o nmme_jfm.png
```

### Arguments
- `--region` — `africa` (default), `camerica`, `casia`, `easia`, `global`, `maritime`, `samerica`, `sasia`.
- `--var` — `prec` (default) or `tmp2m`.
- `--kind` — `anom` (mm/day or K, default), `stdanom`, `prob` (tercile probabilities; NMME only).
- `--model` — `nmme` (default) or one model: `cfsv2`, `cmc1`, `cmc2`, `ncar_ccsm4`, `ncar_cesm1`, `gfdl_spear`, `nasa_geos`.
- `--ic` — initial-conditions month `YYYY-MM`. Default: this month if CPC has published it, else last month. Older ICs stay online.
- `--lead` — months from the IC month to the target month (1 = next month). Default: 1.
- `--seasonal` — the 3-month season starting at the target month.
- `-o`, `--output` — output PNG.

### Output
The PNG as CPC serves it, with provenance; prints the source URL.
