"""Drive OpenHands ``apply_patch`` and ``file_editor``. Runs inside the tools' own environment.

Reads ``{"requests": [...]}`` on stdin, one request per cell:
``{"workdir": str, "tool": "apply_patch" | "file_editor", "edit": {...}, "layer": str}``,
and writes one JSON line on stdout: a list of results (reported, message, exception_type).

``layer == "tool"`` calls the tool's executor. The executor is the tool's error channel: an
observation with ``is_error`` is a refusal the model is told about, and an exception out of
it has left that channel.

``layer == "agent-step"`` sends the same action through the SDK agent's own
``Agent._execute_action_event``, the step that turns a tool call into events. The harness runs
it on a fresh copy of the file only after the tool layer raised, to record whether the agent
loop hands the model an error or lets the exception go further.
"""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace
from typing import Any

from openhands.tools.apply_patch.definition import (
    ApplyPatchAction,
    ApplyPatchExecutor,
    ApplyPatchTool,
)
from openhands.tools.file_editor.definition import FileEditorAction, FileEditorTool
from openhands.tools.file_editor.impl import FileEditorExecutor


def _action(request: dict[str, Any]) -> Any:
    edit = request["edit"]
    if request["tool"] == "apply_patch":
        return ApplyPatchAction(patch=edit["patch"])
    return FileEditorAction(
        command=edit["command"],
        path=f"{request['workdir']}/{edit['path']}",
        old_str=edit["old_str"],
        new_str=edit["new_str"],
    )


def _exception(exc: Exception) -> dict[str, Any]:
    return {
        "reported": "exception",
        "message": f"{type(exc).__name__}: {exc}",
        "exception_type": type(exc).__name__,
    }


def _tool(request: dict[str, Any]) -> dict[str, Any]:
    workdir = request["workdir"]
    executor: Any = (
        ApplyPatchExecutor(workspace_root=workdir)
        if request["tool"] == "apply_patch"
        else FileEditorExecutor(workspace_root=workdir)
    )
    try:
        obs = executor(_action(request))
    except Exception as exc:
        return _exception(exc)
    return {
        "reported": "error" if obs.is_error else "ok",
        "message": obs.text,
        "exception_type": None,
    }


def _agent_step(request: dict[str, Any]) -> dict[str, Any]:
    from openhands.sdk.agent.agent import Agent

    tool_cls: Any = ApplyPatchTool if request["tool"] == "apply_patch" else FileEditorTool
    conv_state = SimpleNamespace(workspace=SimpleNamespace(working_dir=request["workdir"]))
    definition = tool_cls.create(conv_state)[0]
    fake_agent = SimpleNamespace(tools_map={definition.name: definition})
    event = SimpleNamespace(
        tool_name=definition.name,
        action=_action(request),
        id="action",
        tool_call=SimpleNamespace(id="call"),
    )
    try:
        events = Agent._execute_action_event(fake_agent, None, event)  # type: ignore[arg-type]
    except Exception as exc:
        return _exception(exc)
    kinds = [type(e).__name__ for e in events]
    text = " | ".join(str(getattr(e, "error", "")) for e in events)
    return {
        "reported": "error" if "AgentErrorEvent" in kinds else "ok",
        "message": f"{','.join(kinds)}: {text}",
        "exception_type": None,
    }


def main() -> None:
    payload: dict[str, Any] = json.load(sys.stdin)
    results = [
        (_agent_step if r.get("layer") == "agent-step" else _tool)(r) for r in payload["requests"]
    ]
    print(json.dumps(results))


if __name__ == "__main__":
    main()
