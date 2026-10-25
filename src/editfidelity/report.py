"""Render ``results/matrix.md`` from ``results/cells.json`` and hold the fixed-cell rule.

A cell is *fixed* when ``tools/MANIFEST.toml`` lists its hazard under the tool's ``fixed``
key: the pinned release handles that hazard safely and must keep doing so. Any fixed cell whose
class is not safe (``exact``, ``clean-reject`` or ``documented-normalisation``) fails the check,
so a silent corruption, dirty reject or crash on a fixed cell turns the suite red.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import classify as cls
from .corpus import HAZARDS, HAZARDS_BY_NAME, sha256

CELLS = Path("results") / "cells.json"
MATRIX = Path("results") / "matrix.md"

# Every cell must carry these, or it is a lead rather than a finding.
REQUIRED = ("tool", "version", "hazard", "class", "edit", "input_sha256", "reproducer")

# What the tool must have reported for each class.
REPORTED = {
    cls.EXACT: "ok",
    cls.DOCUMENTED: "ok",
    cls.SILENT_CORRUPTION: "ok",
    cls.CLEAN_REJECT: "error",
    cls.DIRTY_REJECT: "error",
    cls.CRASH: "exception",
}

LEGEND = (
    (
        cls.EXACT,
        "reported success; the file is byte-identical to the expected output, and the "
        "mode, symlink and directory listing are unchanged",
    ),
    (cls.CLEAN_REJECT, "reported an error through the tool's own channel and changed nothing"),
    (
        cls.DOCUMENTED,
        "reported success; the bytes differ from the expected output only by a "
        "normalisation the tool's own documentation states (quoted in the notes)",
    ),
    (
        cls.SILENT_CORRUPTION,
        "reported success, and something the edit did not ask for changed "
        "(or the edit was not made)",
    ),
    (cls.DIRTY_REJECT, "reported an error but changed the file anyway"),
    (cls.CRASH, "an exception left the tool instead of an error result"),
)


def load_cells(root: Path) -> list[dict[str, Any]]:
    cells: list[dict[str, Any]] = json.loads((root / CELLS).read_text())
    return cells


def write_cells(root: Path, cells: list[dict[str, Any]]) -> None:
    (root / CELLS).write_text(json.dumps(cells, indent=2, ensure_ascii=False) + "\n")


def merge(old: list[dict[str, Any]], new: list[dict[str, Any]], tools: list[str]) -> list[Any]:
    """Replace ``old``'s cells with ``new`` ones by (tool, hazard); order by tool, then hazard."""
    by_key = {(c["tool"], c["hazard"]): c for c in old}
    by_key.update({(c["tool"], c["hazard"]): c for c in new})
    order = {h.name: i for i, h in enumerate(HAZARDS)}
    rank = {t: i for i, t in enumerate(tools)}
    return sorted(
        by_key.values(), key=lambda c: (rank.get(c["tool"], len(rank)), order[c["hazard"]])
    )


def fixed_violations(cells: list[dict[str, Any]], manifest: dict[str, Any]) -> list[str]:
    """Every fixed cell must be present and safe."""
    found = {(c["tool"], c["hazard"]): c for c in cells}
    problems = []
    for tool, spec in manifest["tool"].items():
        for hazard in spec.get("fixed", []):
            cell = found.get((tool, hazard))
            if cell is None:
                problems.append(f"{tool} / {hazard}: marked fixed but not in {CELLS}")
            elif cell["class"] not in cls.SAFE:
                problems.append(f"{tool} / {hazard}: marked fixed but is {cell['class']}")
    return problems


def uncovered(cells: list[dict[str, Any]], manifest: dict[str, Any]) -> list[str]:
    """Every (tool, hazard) pair must be measured, and every safe cell must be listed as fixed.

    Without the first, deleting a defect cell leaves a green check; without the second, a cell
    that turns safe on a new release stays outside the regression rule.
    """
    found = {(c["tool"], c["hazard"]): c for c in cells}
    problems = []
    for tool, spec in manifest["tool"].items():
        fixed = set(spec.get("fixed", []))
        for hazard in HAZARDS:
            cell = found.get((tool, hazard.name))
            if cell is None:
                problems.append(f"{tool} / {hazard.name}: not in {CELLS}")
            elif cell["class"] in cls.SAFE and hazard.name not in fixed:
                problems.append(f"{tool} / {hazard.name}: {cell['class']} but not marked fixed")
    for tool, hazard in found:
        if tool not in manifest["tool"]:
            problems.append(f"{tool} / {hazard}: tool is not in the manifest")
    if len(found) != len(cells):
        problems.append(f"{CELLS} holds {len(cells) - len(found)} duplicate cell(s)")
    return problems


def incomplete(cells: list[dict[str, Any]]) -> list[str]:
    problems = []
    for c in cells:
        missing = [k for k in REQUIRED if not c.get(k)]
        if c["class"] != cls.CLEAN_REJECT and c.get("observed_sha256") is None:
            missing.append("observed_sha256")
        if missing:
            problems.append(f"{c.get('tool')} / {c.get('hazard')}: missing {', '.join(missing)}")
    return problems


def inconsistent(cells: list[dict[str, Any]], manifest: dict[str, Any]) -> list[str]:
    """Cells whose class does not follow from their own hashes, differences and report.

    ``report --check`` runs without the tools installed, so it cannot re-measure; this keeps a
    hand-edited or stale class in ``results/cells.json`` from passing on the stored word alone.
    """
    problems = []
    for c in cells:
        where = f"{c.get('tool')} / {c.get('hazard')}"
        hazard = HAZARDS_BY_NAME.get(c.get("hazard", ""))
        if hazard is None:
            problems.append(f"{where}: unknown hazard")
            continue
        expected = sha256(hazard.expected) if hazard.expected is not None else None
        kind, observed = c["class"], c.get("observed_sha256")
        reasons = []
        if c.get("input_sha256") != sha256(hazard.data):
            reasons.append("input_sha256 is not the corpus file's")
        if c.get("expected_sha256") != expected:
            reasons.append("expected_sha256 is not the corpus file's")
        if kind not in REPORTED:
            reasons.append(f"unknown class {kind!r}")
        elif c.get("reported") != REPORTED[kind]:
            reasons.append(f"{kind} but the tool reported {c.get('reported')!r}")
        if kind == cls.EXACT and (observed != expected or expected is None or c["differences"]):
            reasons.append("exact but the observed bytes are not the expected ones")
        if kind == cls.CLEAN_REJECT and (
            (observed is not None and observed != c.get("input_sha256")) or c["differences"]
        ):
            reasons.append("clean-reject but the file changed")
        if kind in (cls.SILENT_CORRUPTION, cls.DIRTY_REJECT) and not (
            c["differences"] or observed != (expected if kind == cls.SILENT_CORRUPTION else None)
        ):
            reasons.append(f"{kind} with nothing recorded as changed")
        if kind == cls.DOCUMENTED:
            reasons += _documented_reasons(c, hazard.expected, manifest)
        if reasons:
            problems.append(f"{where}: " + "; ".join(reasons))
    return problems


def _documented_reasons(
    cell: dict[str, Any], expected: bytes | None, manifest: dict[str, Any]
) -> list[str]:
    doc = cell.get("documented")
    stated = manifest["tool"].get(cell["tool"], {}).get("documented", [])
    if doc is None or doc not in stated:
        return ["documented-normalisation without a matching manifest entry"]
    transform = cls.TRANSFORMS.get(doc["transform"])
    if transform is None or expected is None:
        return [f"unknown transform {doc['transform']!r}"]
    if sha256(transform(expected)) != cell.get("observed_sha256"):
        return [f"observed bytes are not the expected ones after {doc['transform']}"]
    return []


def _cell_text(text: str, limit: int = 110) -> str:
    line = text.strip().splitlines()[0] if text.strip() else ""
    line = line if len(line) <= limit else line[:limit] + "…"
    return line.replace("|", "\\|")


def _pin(env: dict[str, Any]) -> str:
    if "integrity" in env:
        return f"npm lockfile; tarball integrity `{env['integrity'][:23]}…`"
    if "commit" in env:
        return f"git `{env['commit'][:12]}`, archive sha256 `{env['source_sha256'][:16]}…`"
    return f"`{env['wheel']}` sha256 `{env['wheel_sha256'][:16]}…`"


def render(cells: list[dict[str, Any]], manifest: dict[str, Any]) -> str:
    tools = [t for t in manifest["tool"] if any(c["tool"] == t for c in cells)]
    found = {(c["tool"], c["hazard"]): c for c in cells}
    fixed = {(t, h) for t, spec in manifest["tool"].items() for h in spec.get("fixed", [])}
    out = [
        "# editfidelity results",
        "",
        f"Generated by `editfidelity report` from `{CELLS}`. Do not edit by hand:",
        "`editfidelity report --check` fails when this file is stale, when a cell lacks its",
        "reproducer or hashes, when a (tool, hazard) pair has no cell, when a cell marked fixed",
        "is not safe, or when a safe cell is not marked fixed.",
        "",
        "Every tool is asked for the same edit (`beta = 2` → `beta = 20`) on each hazard file.",
        "Defects are in bold; a dagger marks a cell that is not in the tool's fixed list.",
        "On a crash, (agent step: ...) gives what the host agent's own step made of it.",
        "",
        "## Matrix",
        "",
        "| hazard | " + " | ".join(f"`{t}`" for t in tools) + " |",
        "|---|" + "---|" * len(tools),
    ]
    for h in HAZARDS:
        row = []
        for t in tools:
            cell = found.get((t, h.name))
            if cell is None:
                row.append("—")
                continue
            text = cell["class"] if cell["class"] in cls.SAFE else f"**{cell['class']}**"
            text = text if (t, h.name) in fixed else text + " †"
            if "agent_step" in cell:
                text += f" (agent step: {cell['agent_step']['reported']})"
            row.append(text)
        out.append(f"| `{h.name}` | " + " | ".join(row) + " |")

    out += ["", "## Counts", ""]
    out.append("| tool | " + " | ".join(cls.CLASSES) + " | fixed |")
    out.append("|---|" + "---:|" * (len(cls.CLASSES) + 1))
    for t in tools:
        mine = [c for c in cells if c["tool"] == t]
        counts = [str(sum(c["class"] == k for c in mine)) for k in cls.CLASSES]
        n_fixed = sum((t, c["hazard"]) in fixed for c in mine)
        out.append(f"| `{t}` | " + " | ".join(counts) + f" | {n_fixed} |")

    out += ["", "## Versions", "", "| tool | project | release | pinned by |", "|---|---|---|---|"]
    for t in tools:
        env = manifest["env"][manifest["tool"][t]["env"]]
        out.append(
            f"| `{t}` | {env['project']} | {env['package']} {env['version']} | {_pin(env)} |"
        )

    out += ["", "## Cells that are not exact or clean-reject", ""]
    out.append("| tool | hazard | class | what changed | what the tool said | observed sha256 |")
    out.append("|---|---|---|---|---|---|")
    notes: list[str] = []
    documented: dict[tuple[str, str, str, str], list[str]] = {}
    for c in cells:
        if c["class"] in (cls.EXACT, cls.CLEAN_REJECT):
            continue
        changed = "; ".join(c["differences"]) or "—"
        said = _cell_text(c["message"]) or "—"
        observed = f"`{c['observed_sha256'][:16]}`" if c.get("observed_sha256") else "—"
        out.append(
            f"| `{c['tool']}` | `{c['hazard']}` | {c['class']} | {changed} | {said} | {observed} |"
        )
        if "agent_step" in c:
            step = c["agent_step"]
            notes.append(
                f"- `{c['tool']}` / `{c['hazard']}`: replayed through the host agent's own step, "
                f"the result is `{step['reported']}`: {_cell_text(step['message'], 160)}"
            )
        if "documented" in c:
            doc = c["documented"]
            documented.setdefault((c["tool"], doc["transform"], doc["quote"], doc["source"]), [])
            documented[(c["tool"], doc["transform"], doc["quote"], doc["source"])].append(
                c["hazard"]
            )
    for t in tools:
        notes += [f"- `{t}`: {note}" for note in manifest["tool"][t].get("notes", [])]
    for (tool, transform, quote, source), hazards in documented.items():
        names = ", ".join(f"`{h}`" for h in hazards)
        notes.append(f'- `{tool}` / {names}: documented `{transform}` — "{quote}" ({source})')
    out += [
        "",
        "Each cell reproduces with",
        "`editfidelity run --tool <tool> --hazard <hazard> --json`.",
    ]
    if notes:
        out += ["", "### Notes", "", *notes]

    out += ["", "## Classes", ""]
    out += [f"- `{name}`: {meaning}." for name, meaning in LEGEND]
    return "\n".join(out) + "\n"
