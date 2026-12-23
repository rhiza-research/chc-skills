---
name: fewsnet-report-brief
description: "Print the instructions an agent follows to write a FEWS NET-style agroclimatic seasonal monitor: the workflow, the writing task and its rules (every number from the facts pack, no field claims without analyst notes), the style guide, the report template and the HTML page to render it with report-dashboard, section prompts, the QA checklist, and a region profile (seasons, report shape, places) for southern Africa, East Africa, West Africa, Afghanistan and Central Asia, or Latin America and the Caribbean. Use before planning or writing such a report."
license: MIT
compatibility: Requires Python 3.12 and uv. No network.
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/brief.py *)
metadata:
  catalog-group: agent-tooling
---

# fewsnet-report-brief

Prints the bundled writing instructions as markdown, one part after another.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/brief.py --region southern_africa [--part system --part task ...]
uv run ${CLAUDE_SKILL_DIR}/scripts/brief.py --list-regions
```

### Arguments
- `--region` — the region profile: `southern_africa`, `east_africa`, `west_africa`, `afghanistan_central_asia`, `latin_america_caribbean`. Needed when the `region` part is printed.
- `--part` — print only these parts, repeatable: `system` (role, workflow with the other report skills, hard rules), `task` (the writing task), `region` (the profile), `style`, `template`, `html` (the page to fill and render with `report-dashboard`), `sections`, `facts_spec` (the facts pack format), `qa`. Default: all but `facts_spec`.
- `--list-regions` — print the profile names and exit.

### Output
Markdown on stdout, each part headed `<!-- part: NAME -->`. Nothing is written.

### Notes
- Read `system` and `region` before `fewsnet-report-plan`; read `task`, `style`, `template`, `html` and `sections` before writing, and `qa` after `fewsnet-report-check`.
- The region profile's "Report shape" (sections, length, how many numbers) overrides the template and the style guide where they differ.
- The profiles for Afghanistan and Latin America have not yet been checked against a written report.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/brief.py --region southern_africa --part task --part region
```
Prints the writing task and the southern Africa profile.
