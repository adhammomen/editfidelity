"""Express the corpus edit in each tool's native input format.

The edit text is what a model would write after viewing the file: the decoded text, with
any byte-order mark dropped and line terminators removed, since viewers show lines, not
``\\r``. One line of context either side is used wherever a format takes context.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .corpus import OLD_LINE, Hazard

# The lines around the edit as a model sees them, for hazards whose file is empty.
_FALLBACK_CONTEXT = ("alpha = 1", OLD_LINE, "gamma = 3")


def visible_lines(hazard: Hazard) -> list[str]:
    """The file as a viewer shows it: decoded, BOM dropped, split into lines."""
    text = hazard.data.decode(hazard.encoding)
    return text.removeprefix("\ufeff").splitlines()


def edit_window(hazard: Hazard) -> tuple[str | None, str, str, str | None]:
    """(line before, old line, new line, line after) around the edited line."""
    lines = visible_lines(hazard)
    if hazard.old_text not in lines:
        return _FALLBACK_CONTEXT[0], hazard.old_text, hazard.new_text, _FALLBACK_CONTEXT[2]
    i = lines.index(hazard.old_text)
    before = lines[i - 1] if i > 0 else None
    after = lines[i + 1] if i + 1 < len(lines) else None
    return before, hazard.old_text, hazard.new_text, after


def apply_patch_edit(hazard: Hazard) -> dict[str, Any]:
    """The ``*** Begin Patch`` format OpenAI documents for GPT-5.1 and OpenHands ships."""
    before, old, new, after = edit_window(hazard)
    body = ["*** Begin Patch", f"*** Update File: {hazard.edit_path}", "@@"]
    if before is not None:
        body.append(" " + before)
    body += ["-" + old, "+" + new]
    if after is not None:
        body.append(" " + after)
    body.append("*** End Patch")
    return {"patch": "\n".join(body)}


def str_replace_edit(hazard: Hazard) -> dict[str, Any]:
    """A ``str_replace`` call as OpenHands ``file_editor`` and SWE-agent ``str_replace_editor``
    take it. The old line is unique, so the model needs no context lines; the path is made
    absolute by the driver."""
    _, old, new, _ = edit_window(hazard)
    return {"command": "str_replace", "path": hazard.edit_path, "old_str": old, "new_str": new}


def cline_editor_edit(hazard: Hazard) -> dict[str, Any]:
    """cline's ``editor`` call: a path relative to the workspace, ``old_text`` and
    ``new_text``."""
    _, old, new, _ = edit_window(hazard)
    return {"path": hazard.edit_path, "old_text": old, "new_text": new}


def cline_apply_patch_edit(hazard: Hazard) -> dict[str, Any]:
    """cline's ``apply_patch`` call: the same patch grammar, passed as ``input``."""
    return {"input": apply_patch_edit(hazard)["patch"]}


def goose_edit_edit(hazard: Hazard) -> dict[str, Any]:
    """goose's developer ``edit`` call: ``path``, ``before`` and ``after``."""
    _, old, new, _ = edit_window(hazard)
    return {"path": hazard.edit_path, "before": old, "after": new}


def _window_lines(hazard: Hazard) -> tuple[list[str], list[str]]:
    before, old, new, after = edit_window(hazard)
    head = [before] if before is not None else []
    tail = [after] if after is not None else []
    return [*head, old, *tail], [*head, new, *tail]


def aider_editblock_edit(hazard: Hazard) -> dict[str, Any]:
    """The reply aider's ``diff`` edit format asks the model for: a file name, then a fenced
    SEARCH/REPLACE block."""
    search, replace = _window_lines(hazard)
    reply = "\n".join(
        [
            hazard.edit_path,
            "```",
            "<<<<<<< SEARCH",
            *search,
            "=======",
            *replace,
            ">>>>>>> REPLACE",
            "```",
            "",
        ]
    )
    return {"format": "diff", "file": hazard.edit_path, "reply": reply}


def aider_udiff_edit(hazard: Hazard) -> dict[str, Any]:
    """The reply aider's ``udiff`` edit format asks for: a fenced unified diff whose hunks start
    ``@@ ... @@`` with no line numbers, as its prompt shows."""
    before, old, new, after = edit_window(hazard)
    body = [f"--- {hazard.edit_path}", f"+++ {hazard.edit_path}", "@@ ... @@"]
    if before is not None:
        body.append(" " + before)
    body += ["-" + old, "+" + new]
    if after is not None:
        body.append(" " + after)
    reply = "\n".join(["```diff", *body, "```", ""])
    return {"format": "udiff", "file": hazard.edit_path, "reply": reply}


@dataclass(frozen=True)
class Adapter:
    name: str
    build_edit: Callable[[Hazard], dict[str, Any]]
    # Extra request fields the driver needs to pick the entry point.
    request: dict[str, str] = field(default_factory=dict)
    # Whether the driver can replay a raising request through the host agent's own step.
    has_agent_step: bool = False


ADAPTERS: dict[str, Adapter] = {
    a.name: a
    for a in (
        Adapter(
            "openhands-apply-patch",
            apply_patch_edit,
            {"tool": "apply_patch"},
            has_agent_step=True,
        ),
        Adapter(
            "openhands-file-editor",
            str_replace_edit,
            {"tool": "file_editor"},
            has_agent_step=True,
        ),
        Adapter("aider-editblock", aider_editblock_edit),
        Adapter("aider-udiff", aider_udiff_edit),
        Adapter("swe-agent-str-replace-editor", str_replace_edit),
        Adapter("cline-editor", cline_editor_edit, {"tool": "editor"}),
        Adapter("cline-apply-patch", cline_apply_patch_edit, {"tool": "apply_patch"}),
        Adapter("goose-edit", goose_edit_edit),
    )
}
