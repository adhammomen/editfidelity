"""Drive SWE-agent's ``str_replace_editor``. Runs inside the SWE-agent environment.

Reads ``{"requests": [...]}`` on stdin, one request per cell:
``{"workdir": str, "edit": {"command": "str_replace", "path": str, "old_str": str,
"new_str": str}}``, and writes one JSON line on stdout: a list of results.

SWE-agent installs its tools as executables in the sandbox and the agent runs them as shell
commands; the model is shown the command's output. The tool's own error channel is a message
on stdout followed by ``sys.exit(<code>)`` with a non-zero code, so a non-zero exit with no
traceback is a refusal the model is told about. A Python traceback is an exception that left
that channel. The command is run with an argument vector (the shell quoting SWE-agent adds is
not re-created), from the work directory, with the tool registry file kept under HOME.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

SOURCE = Path(sys.prefix) / "src"
TOOL = SOURCE / "tools" / "edit_anthropic" / "bin" / "str_replace_editor"
REGISTRY_LIB = SOURCE / "tools" / "registry" / "lib"
NETWORK_REFUSED = "editfidelity: network use refused"


def _run(request: dict[str, Any]) -> dict[str, Any]:
    edit = request["edit"]
    workdir = request["workdir"]
    argv = [
        sys.executable,
        str(TOOL),
        edit["command"],
        f"{workdir}/{edit['path']}",
        "--old_str",
        edit["old_str"],
        "--new_str",
        edit["new_str"],
    ]
    env = {
        **os.environ,
        # Keep the harness's network guard (already on PYTHONPATH) ahead of the tool's library.
        "PYTHONPATH": os.pathsep.join(
            p for p in (os.environ.get("PYTHONPATH"), str(REGISTRY_LIB)) if p
        ),
        "SWE_AGENT_ENV_FILE": str(Path(os.environ["HOME"]) / "swe-agent-env.json"),
    }
    proc = subprocess.run(argv, capture_output=True, text=True, cwd=workdir, env=env, check=False)
    output = (proc.stdout + proc.stderr).strip()
    if NETWORK_REFUSED in proc.stderr:
        # The tool tried to use the network; fail the whole run rather than record a refusal.
        sys.stderr.write(proc.stderr)
        sys.exit(3)
    if "Traceback (most recent call last)" in proc.stderr:
        last = proc.stderr.strip().splitlines()[-1]
        return {
            "reported": "exception",
            "message": last,
            "exception_type": last.split(":", 1)[0],
        }
    return {
        "reported": "ok" if proc.returncode == 0 else "error",
        "message": output if proc.returncode == 0 else f"exit {proc.returncode}: {output}",
        "exception_type": None,
    }


def main() -> None:
    payload: dict[str, Any] = json.load(sys.stdin)
    print(json.dumps([_run(r) for r in payload["requests"]]))


if __name__ == "__main__":
    main()
