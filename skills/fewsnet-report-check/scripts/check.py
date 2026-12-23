# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = [
#   "weather-skills-core>=0.4.2",
# ]
# ///
"""Check a draft FEWS NET-style report against its facts pack: numbers not in the pack, figure references, length and number count against the region's report shape."""

from __future__ import annotations

import html.parser
import json
import math
import re
import statistics
import sys
from pathlib import Path
from typing import ClassVar

from weather_skills_core import DataError, UsageError, weather_skill

# Auto-populated by the version-bump CI workflow. Do not edit manually.
_SKILL_VERSION = "0.0.0"

# Report shape measured on FEWS NET issues (the region profiles of fewsnet-report-brief):
# words incl. captions, Key Messages paragraphs, values with units in the text.
SHAPES = {
    "east_africa": {"words": (1300, 1600), "key_messages": (4, 5), "data_values": (0, 6)},
    "southern_africa": {"words": (1550, 3450), "key_messages": (4, 7), "data_values": (0, 16)},
}

NUM = re.compile(r"(?<![\w.])[-−+]?\d+(?:[.,]\d+)?")
DATA_NUM = re.compile(
    r"(?<![\w.])[-−+]?\d+(?:[.,]\d+)?(?:\s*(?:to|–|-)\s*[-−+]?\d+(?:[.,]\d+)?)?\s*(?:%|percent\b|mm\b|°C|degC|NDVI\b|dekads?\b)"
)  # a value with a unit; a range counts once
MONTH = re.compile(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)")


def body_text(md: str) -> str:
    md = re.sub(r"```.*?```", " ", md, flags=re.DOTALL)
    md = re.sub(r"^\s*[*_]?Source:.*$", "\n", md, flags=re.MULTILINE)
    return re.sub(
        r"^!\[.*$", "\n", md, flags=re.MULTILINE
    )  # figure lines; captions are counted apart


def sentences(text: str) -> list[str]:
    t = re.sub(r"^#.*$", " ", text, flags=re.MULTILINE)
    out = []
    for para in re.split(r"\n\s*\n", t):
        para = re.sub(r"\s+", " ", para).strip()
        out += [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", para) if len(s.split()) > 2]
    return out


def fact_numbers(obj, out: set[float]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            fact_numbers(k, out)
            fact_numbers(v, out)
    elif isinstance(obj, list):
        for v in obj:
            fact_numbers(v, out)
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out.add(float(obj))
    elif isinstance(obj, str):
        for m in re.findall(r"-?\d+(?:\.\d+)?", obj):
            out.add(float(m))


def half_up(v: float, nd: int = 0) -> float:
    q = 10**nd
    return math.floor(abs(v) * q + 0.5) / q


def traceable(x: float, facts: set[float]) -> bool:
    """As written, or rounded half up to 0 or 1 decimals, sign-free ('40 mm below' is -40)."""
    ax = abs(x)
    return any(abs(abs(f) - ax) < 1e-9 or half_up(f) == ax or half_up(f, 1) == ax for f in facts)


def key_message_paragraphs(md: str) -> int | None:
    m = re.search(
        r"^#+\s*Key Messages\s*$(.*?)(?=^#+\s|\Z)",
        md,
        flags=re.MULTILINE | re.DOTALL | re.IGNORECASE,
    )
    if not m:
        return None
    paras = [p.strip() for p in re.split(r"\n\s*\n", m.group(1)) if p.strip()]
    # figure embeds, their source lines and captions are not Key Messages
    return len([p for p in paras if not re.match(r"(!\[|Source:|\*?Figure\s+\d)", p)])


def untraceable(text: str, facts: set[float]) -> list[str]:
    bad = []
    for m in NUM.finditer(text):
        s = m.group(0).replace("−", "-").replace(",", "")
        before = text[max(0, m.start() - 8) : m.start()]
        ctx = text[max(0, m.start() - 12) : m.end() + 12]
        if re.fullmatch(r"(19|20)\d\d", s.lstrip("+-")):
            continue  # a year
        if re.search(r"(Figure|Fig\.|dekad|pentad|period|p)\s*$", before):
            continue  # a figure, dekad or pentad number
        try:
            x = float(s)
        except ValueError:
            continue
        if 1 <= x <= 31 and MONTH.search(ctx):
            continue  # a day of the month
        if not traceable(x, facts):
            bad.append(re.sub(r"\s+", " ", ctx))
    return bad


def check_draft(md: str, facts: dict, region: str | None) -> dict:
    text = body_text(md)
    sents = sentences(text)
    lens = [len(s.split()) for s in sents]
    captions = re.findall(r"^!\[(.*?)\]", md, flags=re.MULTILINE)
    words = len(re.findall(r"\b\w[\w'-]*\b", re.sub(r"^#.*$", "", text, flags=re.MULTILINE)))
    words_all = words + sum(len(c.split()) for c in captions)
    refs = [int(n) for n in re.findall(r"\(Figures? (\d+)", text)]
    first = [n for i, n in enumerate(refs) if n not in refs[:i]]
    numbers = set()
    fact_numbers(facts, numbers)
    figs = [f.get("number") for f in facts.get("figures", [])]
    res = {
        "words": words,
        "words_with_captions": words_all,
        "data_values": len(DATA_NUM.findall(text)),
        "sentences": len(sents),
        "sentence_len_median": statistics.median(lens) if lens else 0,
        "key_messages_paragraphs": key_message_paragraphs(md),
        "headings": re.findall(r"^#{1,3}\s+(.+)$", md, flags=re.MULTILINE),
        "figures_embedded": len(captions),
        "figure_refs_first_mentions": first,
        "untraceable_numbers": untraceable(text, numbers),
        "warnings": [],
    }
    w = res["warnings"]
    if res["key_messages_paragraphs"] is None:
        w.append("no '## Key Messages' section")
    if first != sorted(first):
        w.append(f"figures are first cited out of order: {first}")
    uncited = [n for n in figs if isinstance(n, int) and n not in refs]
    if uncited:
        w.append(f"figures in the pack never cited as (Figure N): {uncited}")
    if len(captions) != len(figs):
        w.append(f"{len(captions)} figures embedded, {len(figs)} in the pack")
    if not facts.get("analyst_notes"):
        # a sentence that says the information is missing is what the brief asks for, not a field claim
        claims = " ".join(
            x
            for x in sentences(text)
            if not re.search(
                r"\b(no field|not (?:available|known|reported)|unknown|no reports?)\b",
                x,
                re.IGNORECASE,
            )
        )
        field = re.findall(
            r"\b(livestock deaths?|planting (?:progress|is underway)|prices? (?:rose|fell|increased|decreased)|"
            r"farmers (?:reported|planted)|reservoir levels?)\b",
            claims,
            flags=re.IGNORECASE,
        )
        if field:
            w.append(
                f"field observations without analyst_notes: {sorted({f.lower() for f in field})}"
            )
    if res["untraceable_numbers"]:
        w.append(f"{len(res['untraceable_numbers'])} number(s) not in the facts pack")
    shape = SHAPES.get(region or "")
    if region and not shape:
        res["shape"] = f"no measured report shape for {region}; length and number checks skipped"
    if shape:
        lo, hi = shape["words"]
        if not lo <= words_all <= hi:
            w.append(f"{words_all} words with captions; the {region} shape is {lo}-{hi}")
        lo, hi = shape["key_messages"]
        km = res["key_messages_paragraphs"]
        if km is not None and not lo <= km <= hi:
            w.append(f"{km} Key Messages paragraphs; the {region} shape is {lo}-{hi}")
        lo, hi = shape["data_values"]
        if not lo <= res["data_values"] <= hi:
            w.append(
                f"{res['data_values']} values with units in the text; the {region} shape is {lo}-{hi}"
            )
    res["passed"] = not w
    return res


class _HtmlToMarkdown(html.parser.HTMLParser):
    """Rebuild the markdown structure of an HTML draft: headings, paragraphs, list items, images.

    Text inside <head>, <script>, <style>, <svg> and the provenance stamp is dropped; the processing
    history sits in a <meta> attribute, which is never text. Markdown kept in <pre> stays as written.
    """

    SKIP: ClassVar[set[str]] = {"head", "script", "style", "svg", "noscript", "template"}
    BLOCK: ClassVar[set[str]] = {
        "p",
        "div",
        "section",
        "article",
        "header",
        "footer",
        "figure",
        "figcaption",
        "br",
        "tr",
        "table",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0
        self.stamp = 0
        # inside <figure>: the image and its caption become one ![caption](src)
        self.figure: dict | None = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.stamp:
            self.stamp += tag == "div"
            return
        if tag == "div" and a.get("id") == "weather_skills_stamp":
            self.stamp = 1
            return
        if tag in self.SKIP:
            self.skip += 1
        elif self.skip:
            return
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.out.append("\n\n- ")  # each list item is its own paragraph (a Key Message)
        elif tag == "figure":
            self.figure = {"src": None, "alt": "", "caption": [], "in_caption": False}
        elif tag == "img" and self.figure is not None:
            self.figure["src"] = self.figure["src"] or a.get("src") or ""
            self.figure["alt"] = self.figure["alt"] or a.get("alt") or ""
        elif tag == "figcaption" and self.figure is not None:
            self.figure["in_caption"] = True
        elif tag == "img":
            self.out.append(f"\n\n![{a.get('alt') or ''}]({a.get('src') or ''})\n\n")
        elif tag in self.BLOCK or tag == "pre":
            self.out.append("\n\n")

    def handle_endtag(self, tag):
        if self.stamp:
            self.stamp -= tag == "div"
            return
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "figcaption" and self.figure is not None:
            self.figure["in_caption"] = False
        elif tag == "figure" and self.figure is not None:
            f, self.figure = self.figure, None
            caption = " ".join("".join(f["caption"]).split()) or f["alt"]
            if f["src"] is not None:
                self.out.append(f"\n\n![{caption}]({f['src']})\n\n")
        elif not self.skip and (
            tag in self.BLOCK or tag in ("pre", "ul", "ol") or tag[:1] == "h" and tag[1:].isdigit()
        ):
            self.out.append("\n\n")

    def handle_data(self, data):
        if self.skip or self.stamp:
            return
        if self.figure is not None:
            if self.figure["in_caption"]:
                self.figure["caption"].append(data)
            return
        self.out.append(data)


def html_to_markdown(text: str) -> str:
    parser = _HtmlToMarkdown()
    parser.feed(text)
    parser.close()
    md = "".join(parser.out)
    md = re.sub(r"[ \t]*\n[ \t]*", "\n", md)  # trim around line breaks
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip() + "\n"


def read_draft(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in (".html", ".htm") or text.lstrip()[:15].lower().startswith(
        ("<!doctype", "<html")
    ):
        return html_to_markdown(text)
    return text


@weather_skill(name="fewsnet-report-check", version=_SKILL_VERSION, output=False)
@weather_skill.argument(
    "--draft",
    type=Path,
    required=True,
    help="The draft report: markdown (.md), or an HTML page holding it (.html; its styling, scripts and "
    "processing history are ignored).",
)
@weather_skill.argument(
    "--facts", type=Path, required=True, help="facts.json from fewsnet-report-facts."
)
@weather_skill.argument(
    "--region",
    help="Region profile whose report shape to check against: southern_africa, east_africa. "
    "Default: the pack's report.profile.",
)
@weather_skill.argument(
    "--strict",
    action="store_true",
    help="Exit with an error when any warning remains (for scripted runs).",
)
def check(draft, facts, region, strict, **kwargs):
    """Check a draft FEWS NET-style report against its facts pack: numbers not in the pack, figure references, length and number count against the region's report shape."""
    for path in (draft, facts):
        if not Path(path).is_file():
            raise UsageError(f"no such file: {path}")
    pack = json.loads(Path(facts).read_text(encoding="utf-8"))
    region = region or pack.get("report", {}).get("profile")
    res = check_draft(read_draft(Path(draft)), pack, region)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(res, indent=1, ensure_ascii=False))
    if strict and not res["passed"]:
        raise DataError(f"{len(res['warnings'])} warning(s): " + "; ".join(res["warnings"]))


if __name__ == "__main__":
    check()
