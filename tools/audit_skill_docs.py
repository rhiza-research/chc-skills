# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml"]
# ///
"""Audit skills against the SKILL.md and script rules of the 'Building Weather Skills' guide.

Covers what `weather-skills-core lint` does not: frontmatter (metadata values are strings,
description/compatibility length, no other skill names in the description), Usage size and
subsections, documented vs declared flags, PEP 723 header, `_SKILL_VERSION`, `**kwargs`,
one-sentence docstrings, and fetcher rules (`--probe-latest`, `metadata.variables`).

Usage:
    uv run --script tools/audit_skill_docs.py skills/ [--json OUT]

Prints one block per skill: ERR (the guide says must), WARN (should), INFO (heuristic,
needs a human look). Advisory: always exits 0.
"""

import ast
import json
import re
import sys
from pathlib import Path

import yaml

GROUPS = {"fetchers", "transforms", "figure", "agent-tooling"}
CANONICAL = {"--bbox", "--date", "--start-time", "--end-time", "--variable", "-v"}
HISTORY_WORDS = re.compile(
    r"\b(no longer|previously|used to|was fixed|now (?:uses|writes|reads|returns|accepts|supports))\b",
    re.IGNORECASE,
)
PLACEHOLDER = re.compile(
    r"\b(IN|OUT|INPUT|OUTPUT)\.zarr\b|YYYY-MM-DD|N/W/S/E|\bVAR\b|\bPATH\b|<[a-z_ -]+>"
)
VERB_STARTS = re.compile(r"^[A-Z][a-z]+\b")


def frontmatter(text):
    if not text.startswith("---"):
        return None, text
    _, fm, body = text.split("---", 2)
    return yaml.safe_load(fm), body


def mask_fences(text):
    """Indent '#' lines inside fenced code so they are not read as headings."""
    out, fenced = [], False
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        out.append(" " + line if fenced and line.startswith("#") else line)
    return "".join(out)


def section(body, heading_re, level=2):
    """Text under a heading up to the next heading of the same or higher level."""
    body = mask_fences(body)
    hashes = "#" * level
    m = re.search(rf"^{hashes}\s+{heading_re}\s*$", body, re.MULTILINE | re.IGNORECASE)
    if not m:
        return None
    rest = body[m.end() :]
    nxt = re.search(rf"^#{{1,{level}}}\s", rest, re.MULTILINE)
    return rest[: nxt.start()] if nxt else rest


def strip_code(text):
    return re.sub(r"```.*?```", "", text, flags=re.DOTALL)


def documented_flags(args_text):
    flags = set()
    for line in args_text.splitlines():
        b = re.match(r"^\s*[-*+]\s+(.*)$", line)
        if b:
            m = re.match(
                r"`(--?[A-Za-z0-9][A-Za-z0-9-]*)[^`]*`(?:,\s*`(--?[A-Za-z0-9][A-Za-z0-9-]*)[^`]*`)?",
                b.group(1),
            )
            if m:
                flags.update(f for f in m.groups() if f)
    return flags


def analyze_script(path):
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    info = {
        "src": src,
        "args": [],
        "fn": None,
        "deco_kwargs": {},
        "module_doc": ast.get_docstring(tree),
    }
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            is_skill = False
            for d in node.decorator_list:
                if not isinstance(d, ast.Call):
                    continue
                f = d.func
                name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                if name == "argument":
                    flags = [a.value for a in d.args if isinstance(a, ast.Constant)]
                    kw = {k.arg: k.value for k in d.keywords}
                    info["args"].append((flags, kw))
                    is_skill = True
                elif name == "weather_skill":
                    info["deco_kwargs"] = {k.arg: k.value for k in d.keywords}
                    is_skill = True
            if is_skill:
                info["fn"] = node
    return info


def audit(skill_dir, all_names):
    out = []

    def add(level, msg):
        out.append((level, msg))

    name = skill_dir.name
    md = skill_dir / "SKILL.md"
    scripts = (
        sorted((skill_dir / "scripts").glob("*.py")) if (skill_dir / "scripts").is_dir() else []
    )

    # Layout
    if not md.is_file():
        add("ERR", "no SKILL.md")
        return out
    if len(scripts) != 1:
        add("ERR", f"scripts/ holds {len(scripts)} .py files; the doc says one script")
    if not (skill_dir / "tests").is_dir() or not list((skill_dir / "tests").glob("test_*.py")):
        add("ERR", "no tests/test_*.py")

    text = md.read_text(encoding="utf-8")
    fm, body = frontmatter(text)
    if not isinstance(fm, dict):
        add("ERR", "frontmatter missing or not a mapping")
        return out
    meta = fm.get("metadata") or {}

    # Frontmatter
    if fm.get("name") != name:
        add("ERR", f"name {fm.get('name')!r} does not match folder")
    desc = fm.get("description") or ""
    if not desc:
        add("ERR", "no description")
    elif len(desc) > 800:
        add("WARN", f"description {len(desc)} chars (> 800)")
    others = [
        n for n in all_names if n != name and re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", desc)
    ]
    if others:
        add("WARN", f"description names other skills: {', '.join(others)}")
    comp = fm.get("compatibility") or ""
    if not comp:
        add("WARN", "no compatibility")
    elif len(comp) > 500:
        add("WARN", f"compatibility {len(comp)} chars (> 500)")
    if "license" not in fm:
        add("INFO", "no license field")
    group = meta.get("catalog-group")
    if group not in GROUPS:
        add("ERR", f"metadata.catalog-group {group!r} not one of {sorted(GROUPS)}")
    for k, v in meta.items():
        if not isinstance(v, str):
            add("ERR", f"metadata.{k} is a {type(v).__name__}, must be a string (space-separated)")
    if scripts:
        at = fm.get("allowed-tools") or ""
        want = f"uv run ${{CLAUDE_SKILL_DIR}}/scripts/{scripts[0].name}"
        if want not in at:
            add("WARN", f"allowed-tools does not scope to {want}")

    # Body
    usage = section(body, "Usage")
    if usage is None:
        add("ERR", "no '## Usage' section")
    else:
        if len(usage) > 3500:
            add("WARN", f"Usage section {len(usage)} chars (> 3500)")
        subs = re.findall(r"^###\s+(.+?)\s*$", usage, re.MULTILINE)
        low = [s.lower() for s in subs]
        for need in ("arguments", "output", "example"):
            if not any(s.startswith(need) for s in low):
                add("WARN", f"Usage has no '### {need.title()}' subsection")
        order = [
            s
            for s in low
            if s.split()[0] in ("arguments", "output", "notes", "example", "examples")
        ]
        canon = ["arguments", "output", "notes", "example"]
        seq = [
            canon.index(s.split()[0].rstrip("s") if s.startswith("example") else s.split()[0])
            for s in order
        ]
        if seq != sorted(seq):
            add("INFO", f"Usage subsections out of order: {subs}")
        ex = section(usage, r"Examples?", level=3)
        if ex is not None:
            code = "\n".join(re.findall(r"```(?:bash)?\n(.*?)```", ex, re.DOTALL))
            if PLACEHOLDER.search(code):
                add(
                    "WARN",
                    f"Example uses placeholders: {sorted({m.group(0) for m in PLACEHOLDER.finditer(code)})}",
                )
            if not strip_code(ex).strip():
                add("INFO", "Example has no line saying what it produces")
    body = mask_fences(body)
    if desc and desc.strip()[:60] in body:
        add("INFO", "body repeats the description")
    hist = sorted({m.group(0).lower() for m in HISTORY_WORDS.finditer(strip_code(body))})
    if hist:
        add("WARN", f"history wording in body: {hist}")

    if not scripts:
        return out
    script = scripts[0]
    if script.stem in sys.stdlib_module_names:
        add("ERR", f"script {script.name} shadows a stdlib module")
    try:
        info = analyze_script(script)
    except SyntaxError as exc:
        add("ERR", f"script does not parse: {exc}")
        return out
    src = info["src"]

    # Script header
    pep = re.search(r"^# /// script\n(.*?)^# ///", src, re.MULTILINE | re.DOTALL)
    if not pep:
        add("ERR", "no PEP 723 block")
    elif "weather-skills-core" not in pep.group(1):
        add("ERR", "PEP 723 block does not list weather-skills-core")
    else:
        pin = re.search(r'"weather-skills-core([^"]*)"', pep.group(1))
        if pin and not pin.group(1).startswith(">="):
            add("INFO", f"core dependency spelled {pin.group(0)}")
    if not re.search(r"^_SKILL_VERSION\s*=", src, re.MULTILINE):
        add("ERR", "no _SKILL_VERSION")
    v = info["deco_kwargs"].get("version")
    if not (isinstance(v, ast.Name) and v.id == "_SKILL_VERSION"):
        add("ERR", "@weather_skill version is not _SKILL_VERSION")
    dn = info["deco_kwargs"].get("name")
    if isinstance(dn, ast.Constant) and dn.value != name:
        add("ERR", f"@weather_skill name {dn.value!r} != folder")
    if "version" in meta:
        sv = re.search(r'^_SKILL_VERSION\s*=\s*"([^"]+)"', src, re.MULTILINE)
        if sv and sv.group(1) != str(meta["version"]):
            add("ERR", f"metadata.version {meta['version']} != _SKILL_VERSION {sv.group(1)}")

    fn = info["fn"]
    if fn is None:
        add("ERR", "no @weather_skill function found")
        return out
    if fn.args.kwarg is None:
        add("ERR", "skill function has no **kwargs")
    fdoc = ast.get_docstring(fn)
    if not fdoc:
        add("WARN", "skill function has no docstring (--help description)")
    else:
        first = " ".join(fdoc.split())
        if not VERB_STARTS.match(first):
            add("INFO", f"docstring does not start with a verb: {first[:50]!r}")
        if first.count(". ") >= 1:
            add("INFO", "docstring is more than one sentence")
        if info["module_doc"] and " ".join(info["module_doc"].split()) != first:
            add("INFO", "module docstring differs from function docstring")

    output_on = not (
        isinstance(info["deco_kwargs"].get("output"), ast.Constant)
        and info["deco_kwargs"]["output"].value is False
    )
    declared = set()
    has_probe = probe_flag = False
    for flags, kw in info["args"]:
        declared.update(f for f in flags if f.startswith("-"))
        if set(flags) & {"-o", "--output"}:
            add("ERR", "declares -o/--output (core owns it)")
        if "--probe-latest" in flags:
            has_probe = True
            p = kw.get("probe")
            probe_flag = isinstance(p, ast.Constant) and p.value is True
        for f in flags:
            stem = f.lstrip("-").replace("-", "_")
            if (
                stem in ("bbox", "date", "start_time", "end_time", "variable")
                and f not in CANONICAL
            ):
                add("ERR", f"non-canonical spelling {f}")
            if f in ("--start", "--end", "--start-date", "--end-date", "--region-bbox", "--var"):
                add("WARN", f"{f} looks like a shared argument under another name")
        t = kw.get("type")
        if (
            isinstance(t, ast.Name)
            and t.id in ("str",)
            and any(re.search(r"zarr", f) for f in flags)
        ):
            add("INFO", f"{flags} looks like a Zarr input declared as str, not Dataset(...)")

    # Arguments documented (strict: in the Arguments subsection)
    args_text = section(usage or "", r"Arguments?", level=3) or ""
    doc_flags = documented_flags(args_text)
    long_declared = {f for f in declared if f.startswith("--")}
    if output_on:
        long_declared.add("--output")
    for f in sorted(long_declared):
        short = {g for flags, _ in info["args"] if f in flags for g in flags}
        if not (short & doc_flags) and f not in doc_flags:
            add("WARN", f"{f} is declared but not listed under ### Arguments")
    negated = {"--no-" + f[2:] for f in declared if f.startswith("--")}
    for f in sorted(doc_flags - declared - negated - {"-o", "--output", "-h", "--help"}):
        if f.startswith("--"):
            add("WARN", f"### Arguments lists {f}, which the script does not declare")

    # Errors and missing values
    body_src = ast.get_source_segment(src, fn) or ""
    for exc in sorted(
        set(re.findall(r"raise (ValueError|RuntimeError|Exception|KeyError|SystemExit)\(", src))
    ):
        add("INFO", f"raises {exc} (doc: UsageError / DataError)")
    if re.search(r"\bsys\.exit\(", src):
        add("INFO", "calls sys.exit() directly")
    if re.search(r"\.fillna\(\s*0(\.0)?\s*\)", src):
        add("INFO", "fillna(0) somewhere: check missing values stay NaN")
    if re.search(r"except Exception\s*:", src) or re.search(r"except\s*:", src):
        add("INFO", "broad except: check it does not hide failures")
    if re.search(r'\[\s*["\']lat["\']\s*\]|\.sel\(lat=|\.isel\(lat=', body_src):
        add("INFO", "hard-codes the 'lat' dim name")

    # Fetchers
    if group == "fetchers":
        if not has_probe:
            add("ERR", "fetcher has no --probe-latest")
        elif not probe_flag:
            add("ERR", "--probe-latest declared without probe=True (-o stays required)")
        if not meta.get("variables") and "--variable" in declared:
            add("WARN", "fetcher takes --variable but has no metadata.variables")
        if "weather_skills_source" not in src:
            add("WARN", "fetcher never sets weather_skills_source")
        if re.search(r'["\']units["\']\s*[:\]=]\s*=?\s*["\']mm["\']', src) and "precip" in src:
            add("INFO", "writes units 'mm': check rainfall is stored as a rate")
    envs = set(re.findall(r"require_env\(\s*([^)]*)\)", src))
    env_names = set(re.findall(r'["\']([A-Z][A-Z0-9_]+)["\']', " ".join(envs)))
    getenvs = set(re.findall(r'os\.environ(?:\.get)?[\[(]\s*["\']([A-Z][A-Z0-9_]+)', src)) | set(
        re.findall(r'os\.getenv\(\s*["\']([A-Z][A-Z0-9_]+)', src)
    )
    if getenvs and not envs:
        add("WARN", f"reads env vars {sorted(getenvs)} without require_env()")
    req = (
        set((meta.get("required-env") or "").split())
        if isinstance(meta.get("required-env"), str)
        else set()
    )
    for e in sorted(env_names | getenvs):
        if e not in comp:
            add("WARN", f"env var {e} not described in compatibility")
    for e in sorted(env_names - req):
        add("INFO", f"require_env({e}) but {e} not in metadata.required-env (fine if optional)")
    return out


def main():
    root = Path(sys.argv[1])
    dirs = sorted(p for p in root.iterdir() if (p / "SKILL.md").is_file())
    names = [d.name for d in dirs]
    report = {}
    for d in dirs:
        report[d.name] = audit(d, names)
    totals = {"ERR": 0, "WARN": 0, "INFO": 0}
    for n, fs in report.items():
        for lvl, _ in fs:
            totals[lvl] += 1
        print(
            f"\n== {n}  ({sum(1 for l, _ in fs if l == 'ERR')} ERR, {sum(1 for l, _ in fs if l == 'WARN')} WARN, {sum(1 for l, _ in fs if l == 'INFO')} INFO)"
        )
        for lvl, msg in sorted(fs, key=lambda x: ["ERR", "WARN", "INFO"].index(x[0])):
            print(f"  {lvl:4} {msg}")
    print(f"\nTOTAL over {len(report)} skills: {totals}")
    if "--json" in sys.argv:
        Path(sys.argv[sys.argv.index("--json") + 1]).write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
