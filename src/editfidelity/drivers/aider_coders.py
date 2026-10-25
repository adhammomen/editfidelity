"""Drive aider's edit-block and unified-diff appliers. Runs inside aider's own environment.

Reads ``{"requests": [...]}`` on stdin, one request per cell:
``{"workdir": str, "edit": {"format": "diff" | "udiff", "reply": str, "file": str}}``,
and writes one JSON line on stdout: a list of results (reported, message, exception_type).

The reply is what a model would have sent. It is placed where aider keeps the model's
response (``partial_response_content``) and the coder's own ``apply_updates`` runs: it parses
the reply, dry-runs, applies, and turns failures into ``reflected_message``, the text aider
sends back to the model. That message is the tool's error channel. Errors aider shows only on
the user's terminal (``io.tool_error``) are recorded too, marked as not sent to the model,
because a message the model never sees cannot stop it. No model is called: the
model name is registered locally so aider does not fetch its model database, litellm is told
to use its bundled price list (the runner sets ``LITELLM_LOCAL_MODEL_COST_MAP``), and HOME
points inside the work directory.
"""

from __future__ import annotations

import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from typing import Any

from aider import models
from aider.coders import Coder
from aider.io import InputOutput

FAKE_MODEL = "editfidelity/scripted"
models.model_info_manager.local_model_metadata[FAKE_MODEL] = {
    "max_input_tokens": 128000,
    "max_output_tokens": 8192,
    "litellm_provider": "editfidelity",
    "mode": "chat",
}


class _RecordingIO(InputOutput):  # type: ignore[misc]
    """aider's own IO, keeping every message it shows the user as an error."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.errors: list[str] = []

    def tool_error(self, message: str = "", strip: bool = True) -> None:
        self.errors.append(str(message))
        super().tool_error(message, strip)


def _run(request: dict[str, Any]) -> dict[str, Any]:
    edit = request["edit"]
    workdir = request["workdir"]
    captured = io.StringIO()
    try:
        with redirect_stdout(captured), redirect_stderr(captured):
            aio = _RecordingIO(pretty=False, yes=True, fancy_input=False, chat_history_file=None)
            coder = Coder.create(
                main_model=models.Model(FAKE_MODEL),
                edit_format=edit["format"],
                io=aio,
                fnames=[f"{workdir}/{edit['file']}"],
                use_git=False,
                auto_commits=False,
                dirty_commits=False,
                auto_lint=False,
                auto_test=False,
                map_tokens=0,
                suggest_shell_commands=False,
                detect_urls=False,
            )
            coder.root = workdir
            coder.partial_response_content = edit["reply"]
            coder.reflected_message = None
            edited = coder.apply_updates()
    except Exception as exc:
        return {
            "reported": "exception",
            "message": f"{type(exc).__name__}: {exc}",
            "exception_type": type(exc).__name__,
        }
    reflected = coder.reflected_message
    if reflected:
        return {"reported": "error", "message": str(reflected), "exception_type": None}
    if aio.errors:
        # The model is told nothing; aider carries on as if the reply had been applied.
        shown = list(dict.fromkeys(e.strip() for e in aio.errors if e.strip()))
        message = "not sent to the model; terminal only: " + " / ".join(shown)
    else:
        tail = captured.getvalue().strip().splitlines()
        message = tail[-1] if tail else f"edited: {sorted(edited)}"
    return {"reported": "ok", "message": message, "exception_type": None}


def main() -> None:
    payload: dict[str, Any] = json.load(sys.stdin)
    print(json.dumps([_run(r) for r in payload["requests"]]))


if __name__ == "__main__":
    main()
