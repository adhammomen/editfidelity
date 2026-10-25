"""Run one tool against the corpus and record a cell per hazard."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tomllib
from pathlib import Path
from typing import Any

from . import classify as cls
from .adapters import ADAPTERS
from .corpus import HAZARDS, HAZARDS_BY_NAME, LINK_NAME, TARGET_NAME, Hazard, materialise, sha256

DRIVERS = Path(__file__).parent / "drivers"
# Loaded into every driver process; any non-loopback lookup or connection exits with this code.
OFFLINE = DRIVERS / "offline"
OFFLINE_EXIT = 3
MESSAGE_LIMIT = 400
DRIVER_TIMEOUT_S = 120


class HarnessError(Exception):
    """The harness could not measure a cell. Never a tool result."""


def find_root(start: Path | None = None) -> Path:
    here = (start or Path.cwd()).resolve()
    for candidate in (here, *here.parents):
        if (candidate / "tools" / "MANIFEST.toml").is_file():
            return candidate
    raise HarnessError("no tools/MANIFEST.toml above the current directory")


def load_manifest(root: Path) -> dict[str, Any]:
    with (root / "tools" / "MANIFEST.toml").open("rb") as f:
        return tomllib.load(f)


def driver_argv(root: Path, env: str, spec: dict[str, Any], driver: str) -> list[str]:
    """The command that runs ``driver`` for this environment."""
    home = root / "work" / "tools" / env
    runtime = spec.get("runtime", "python")
    if runtime == "cargo":
        # The driver is Rust source, built into the environment by `editfidelity install`.
        binary = home / "bin" / Path(driver).stem
        if not binary.exists():
            raise HarnessError(
                f"environment {env!r} is not installed; run: editfidelity install {env}"
            )
        return [str(binary)]
    if runtime == "node":
        if not (home / "node_modules").is_dir():
            raise HarnessError(
                f"environment {env!r} is not installed; run: editfidelity install {env}"
            )
        guard = (OFFLINE / "offline.mjs").as_uri()
        return [node_binary(spec), "--import", guard, str(DRIVERS / driver)]
    python = home / "bin" / "python"
    if not python.exists():
        raise HarnessError(f"environment {env!r} is not installed; run: editfidelity install {env}")
    return [str(python), str(DRIVERS / driver)]


def node_binary(spec: dict[str, Any]) -> str:
    """``node`` from PATH, refused unless its major version is the pinned one."""
    node = shutil.which("node")
    if node is None:
        raise HarnessError("node is not on PATH")
    version = subprocess.run(
        [node, "--version"], capture_output=True, text=True, check=True
    ).stdout.strip()
    if version.lstrip("v").split(".")[0] != str(spec["node_major"]):
        raise HarnessError(f"node {version}; this environment is pinned to {spec['node_major']}.x")
    return node


def snapshot(hazard: Hazard, workdir: Path) -> cls.Snapshot:
    target = workdir / TARGET_NAME
    link = workdir / LINK_NAME
    exists = target.is_file() and not target.is_symlink()
    return cls.Snapshot(
        data=target.read_bytes() if exists else None,
        mode=stat.S_IMODE(target.lstat().st_mode) if exists else None,
        link_intact=(link.is_symlink() and str(link.readlink()) == TARGET_NAME)
        if hazard.via_symlink
        else None,
        names=tuple(sorted(p.name for p in workdir.iterdir())),
    )


def _drive(root: Path, argv: list[str], env: str, requests: list[dict[str, Any]]) -> list[Any]:
    """Send every request to one driver process; it answers with one result per request."""
    home = root / "work" / "home"
    home.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        argv,
        input=json.dumps({"requests": requests}),
        capture_output=True,
        text=True,
        timeout=DRIVER_TIMEOUT_S,
        check=False,
        # Tools may cache under HOME; keep that inside work/ and out of the user's home.
        # PYTHONPATH loads the network guard (OFFLINE/sitecustomize.py) into every Python process.
        # litellm, which the OpenHands and aider environments import, otherwise downloads its
        # model price list at import time.
        env={
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(home),
            "LC_ALL": "C.UTF-8",
            "EDITFIDELITY_ENV": str(root / "work" / "tools" / env),
            "PYTHONPATH": str(OFFLINE),
            "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        },
        cwd=home,
    )
    lines = proc.stdout.strip().splitlines()
    if proc.returncode == OFFLINE_EXIT:
        raise HarnessError(f"driver {argv[-1]} used the network: {proc.stderr.strip()[-400:]}")
    if proc.returncode != 0 or not lines:
        output = (proc.stderr + proc.stdout)[-800:]
        raise HarnessError(f"driver {argv[-1]} failed ({proc.returncode}): {output}")
    results: list[Any] = json.loads(lines[-1])
    if len(results) != len(requests):
        raise HarnessError(f"driver {argv[-1]} answered {len(results)} of {len(requests)}")
    return results


def _normalise(message: str, workdir: Path) -> str:
    text = message.replace(str(workdir), "<workdir>")
    return text if len(text) <= MESSAGE_LIMIT else text[:MESSAGE_LIMIT] + "…"


def _fresh(workdir: Path) -> None:
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)


def _documented(spec: dict[str, Any]) -> list[cls.Documented]:
    return [
        cls.Documented(d["transform"], d["quote"], d["source"]) for d in spec.get("documented", [])
    ]


def run_tool(root: Path, tool: str, hazards: list[str] | None = None) -> list[dict[str, Any]]:
    """Run one tool on the chosen hazards (all by default), in one driver process."""
    manifest = load_manifest(root)
    spec = manifest["tool"][tool]
    env = manifest["env"][spec["env"]]
    argv = driver_argv(root, spec["env"], env, spec["driver"])
    adapter = ADAPTERS[tool]
    documented = _documented(spec)
    chosen = [h for h in HAZARDS if hazards is None or h.name in hazards]

    workdirs = {h.name: root / "work" / "runs" / tool / h.name for h in chosen}
    edits = {h.name: adapter.build_edit(h) for h in chosen}
    requests = {
        h.name: {**adapter.request, "workdir": str(workdirs[h.name]), "edit": edits[h.name]}
        for h in chosen
    }
    befores = {}
    for h in chosen:
        _fresh(workdirs[h.name])
        materialise(h, workdirs[h.name])
        befores[h.name] = snapshot(h, workdirs[h.name])
    results = _drive(
        root, argv, spec["env"], [{**requests[h.name], "layer": "tool"} for h in chosen]
    )

    cells: list[dict[str, Any]] = []
    for h, result in zip(chosen, results, strict=True):
        workdir, before = workdirs[h.name], befores[h.name]
        after = snapshot(h, workdir)
        verdict = cls.classify(h, result["reported"], before, after, documented)
        cell: dict[str, Any] = {
            "tool": tool,
            "package": env["package"],
            "version": env["version"],
            "hazard": h.name,
            "class": verdict,
            "reported": result["reported"],
            "message": _normalise(result.get("message") or "", workdir),
            "exception_type": result.get("exception_type"),
            "differences": cls.differences(h, before, after)
            if verdict not in (cls.EXACT, cls.CLEAN_REJECT)
            else [],
            "input_sha256": sha256(h.data),
            "observed_sha256": sha256(after.data) if after.data is not None else None,
            "expected_sha256": sha256(h.expected) if h.expected is not None else None,
            "observed_mode": oct(after.mode) if after.mode is not None else None,
            "edit": edits[h.name],
            "reproducer": f"editfidelity run --tool {tool} --hazard {h.name} --json",
        }
        if verdict == cls.DOCUMENTED:
            doc = cls.matching_documented(h, after, documented)
            assert doc is not None
            cell["documented"] = {
                "transform": doc.transform,
                "quote": doc.quote,
                "source": doc.source,
            }
        cells.append(cell)

    crashed = [c for c in cells if c["class"] == cls.CRASH]
    if crashed and adapter.has_agent_step:
        replays = []
        for c in crashed:
            h = HAZARDS_BY_NAME[c["hazard"]]
            _fresh(workdirs[h.name])
            materialise(h, workdirs[h.name])
            replays.append({**requests[h.name], "layer": "agent-step"})
        hosts = _drive(root, argv, spec["env"], replays)
        for c, host in zip(crashed, hosts, strict=True):
            c["agent_step"] = {
                "reported": host["reported"],
                "message": _normalise(host.get("message") or "", workdirs[c["hazard"]]),
            }
    return cells
