# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.2",
#   "pillow>=10",
# ]
# ///
"""Lay out several figure PNGs (fetched maps, rendered plots) side by side in one PNG, with a label above each."""

from __future__ import annotations

import math
import sys
from pathlib import Path

from weather_skills_core import UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.0"


def _font(size: int):
    from PIL import ImageFont

    for name in ("DejaVuSans.ttf", "arial.ttf", "Arial.ttf", "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _parse_input(spec: str) -> tuple[Path, str | None]:
    path, _, label = spec.partition("=")
    if not path.lower().endswith((".png", ".jpg", ".jpeg")):
        raise UsageError(f"-i takes PATH.png or PATH.png=LABEL, got {spec!r}.")
    return Path(path), (label or None)


@weather_skill(name="figure-panels", version=_SKILL_VERSION)
@weather_skill.argument(
    "--input",
    "-i",
    action="append",
    required=True,
    dest="inputs",
    help="A PNG or JPG, optionally with its panel label: maps/p01.png='Last pentad'. Repeat; panels fill row by row.",
)
@weather_skill.argument(
    "--cols", type=int, help="Panels per row. Default: all in one row up to 3, else 3."
)
@weather_skill.argument("--title", help="Title across the top.")
@weather_skill.argument("--caption", help="Small text under the panels (e.g. the source).")
@weather_skill.argument(
    "--panel-width",
    type=int,
    default=900,
    help="Width each panel is scaled to, in pixels (aspect kept). Default: 900.",
)
@weather_skill.argument("--letters", action="store_true", help="Prefix labels with (a), (b), ...")
def panels(inputs, cols, title, caption, panel_width, letters, output, **kwargs):
    """Lay out several figure PNGs side by side in one PNG, with a label above each."""
    from PIL import Image, ImageDraw

    if len(inputs) < 2:
        raise UsageError("give at least two -i images; one image needs no panel layout.")
    if panel_width < 100:
        raise UsageError("--panel-width must be at least 100 pixels.")
    items = [_parse_input(s) for s in inputs]
    for path, _ in items:
        if not path.is_file():
            raise UsageError(f"no such image: {path}")
    cols = cols or (min(len(items), 3))
    if cols < 1:
        raise UsageError("--cols must be >= 1.")
    rows = math.ceil(len(items) / cols)

    images = []
    for path, _ in items:
        im = Image.open(path).convert("RGB")
        h = round(im.height * panel_width / im.width)
        images.append(im.resize((panel_width, h), Image.LANCZOS))
    row_h = [max(im.height for im in images[r * cols : (r + 1) * cols]) for r in range(rows)]

    pad = max(10, panel_width // 60)
    label_font = _font(max(14, panel_width // 32))
    title_font = _font(max(18, panel_width // 22))
    cap_font = _font(max(12, panel_width // 45))
    label_h = label_font.size + pad if any(lbl for _, lbl in items) or letters else 0
    title_h = title_font.size + 2 * pad if title else 0
    cap_h = cap_font.size + 2 * pad if caption else 0
    width = cols * panel_width + (cols + 1) * pad
    height = title_h + sum(row_h) + rows * (label_h + pad) + pad + cap_h

    canvas = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(canvas)
    if title:
        tw = draw.textlength(title, font=title_font)
        draw.text(((width - tw) / 2, pad), title, fill="black", font=title_font)
    y = title_h + pad
    for r in range(rows):
        for c in range(cols):
            i = r * cols + c
            if i >= len(images):
                break
            x = pad + c * (panel_width + pad)
            label = items[i][1] or ""
            if letters:
                label = f"({chr(97 + i)}) {label}".strip()
            if label:
                draw.text((x, y), label, fill="black", font=label_font)
            canvas.paste(images[i], (x, y + label_h))
        y += label_h + row_h[r] + pad
    if caption:
        draw.text((pad, y), caption, fill="#444444", font=cap_font)

    output = Path(output)
    if output.suffix.lower() != ".png":
        raise UsageError("-o must end in .png.")
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output)
    print(f"{len(images)} panels, {rows} x {cols}, {width} x {height} px", file=sys.stderr)
    return output


if __name__ == "__main__":
    panels()
