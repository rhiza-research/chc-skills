---
name: figure-panels
description: "Lay out several figure images (PNG or JPG: fetched CHC or USGS maps, rendered plots) side by side in one PNG grid, scaled to one width, with a label above each panel, optional (a), (b), ... letters, a title and a source caption. Use to compare maps on one page, such as rainfall anomalies over the last 1, 6 and 18 pentads, or total, anomaly and percent of average for one season; for panels drawn from data on one shared colorbar use plot."
license: MIT
compatibility: Requires Python 3.12 and uv. Local images only; no network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/panels.py *)
metadata:
  catalog-group: figure
---

# figure-panels

Pastes existing images into a grid. It does not redraw them, so each panel keeps its own legend and title as published.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/panels.py -i p01.png="Last pentad" -i p06.png="Last 6 pentads" -i p18.png="Last 18 pentads" \
  [--cols N] [--title TEXT] [--caption TEXT] [--letters] [--panel-width 900] -o panels.png
```

### Arguments
- `-i`, `--input` — `PATH` or `PATH=LABEL`, repeat (at least two). Panels fill row by row in the order given.
- `--cols` — panels per row. Default: all in one row up to three, else three.
- `--title` — text centred across the top.
- `--caption` — small grey text under the panels, e.g. the source line.
- `--letters` — prefix labels with (a), (b), …
- `--panel-width` — pixels each image is scaled to (aspect kept). Default: 900.
- `-o`, `--output` — output PNG.

### Output
The PNG, with provenance. Printed: the number of panels, the grid and the size in pixels.

### Notes
- Each image keeps its own colour scale. Panels whose scales differ (a 1-pentad and an 18-pentad anomaly map) are not comparable colour for colour; say so in the caption or text.
- Images of different heights in one row are top-aligned.
