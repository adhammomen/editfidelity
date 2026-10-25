"""Command line: ``editfidelity corpus|install|run|report``."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path
from typing import Any

from . import report
from .adapters import ADAPTERS
from .corpus import HAZARDS_BY_NAME, manifest_text
from .runner import (
    DRIVERS,
    HarnessError,
    driver_argv,
    find_root,
    load_manifest,
    node_binary,
    run_tool,
)

CORPUS_MANIFEST = Path("corpus") / "manifest.json"


def _corpus(args: argparse.Namespace) -> int:
    root = find_root()
    path = root / CORPUS_MANIFEST
    text = manifest_text()
    if args.check:
        if not path.exists() or path.read_text() != text:
            print(f"{CORPUS_MANIFEST} is stale; run: editfidelity corpus --write", file=sys.stderr)
            return 1
        print(f"{CORPUS_MANIFEST} matches the corpus ({len(HAZARDS_BY_NAME)} hazards)")
        return 0
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)
    print(f"wrote {CORPUS_MANIFEST}")
    return 0


def _unpack_source(env: dict[str, Any], target: Path) -> None:
    """Fetch a pinned source archive, check its sha256, and unpack it into ``target/src``."""
    with urllib.request.urlopen(env["source"], timeout=60) as response:
        data = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != env["source_sha256"]:
        raise HarnessError(f"{env['source']}: sha256 {digest}, pinned {env['source_sha256']}")
    staging = target / "src.unpack"
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        archive.extractall(staging, filter="data")
    (staging / env["source_prefix"]).rename(target / "src")
    shutil.rmtree(staging)


def _install_node(root: Path, env: dict[str, Any], target: Path) -> None:
    """``npm ci`` from the committed lockfile (every package pinned by integrity hash), with
    install scripts disabled."""
    node_binary(env)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    for name in ("package.json", "package-lock.json"):
        shutil.copyfile(root / env["lock"] / name, target / name)
    subprocess.run(
        ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=target, check=True
    )


def _install_cargo(root: Path, env: dict[str, Any], target: Path) -> None:
    """Unpack the pinned source archive, add each Rust driver as an example of the named crate,
    and build it with ``cargo --locked`` (the release's own Cargo.lock and rust-toolchain)."""
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo")
    if not Path(cargo).exists():
        raise HarnessError("cargo is not installed")
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    _unpack_source(env, target)
    crate = target / "src" / env["crate_dir"]
    (target / "bin").mkdir()
    drivers = sorted(
        {
            spec["driver"]
            for spec in load_manifest(root)["tool"].values()
            if spec["env"] == env["name"]
        }
    )
    for driver in drivers:
        example = Path(driver).stem
        (crate / "examples").mkdir(exist_ok=True)
        shutil.copyfile(DRIVERS / driver, crate / "examples" / f"{example}.rs")
        subprocess.run(
            [cargo, "build", "--locked", "--release", "-p", env["crate"], "--example", example],
            cwd=target / "src",
            env={**os.environ, "CARGO_TARGET_DIR": str(target / "target")},
            check=True,
        )
        shutil.copy2(target / "target" / "release" / "examples" / example, target / "bin" / example)


def _install(args: argparse.Namespace) -> int:
    root = find_root()
    envs = load_manifest(root)["env"]
    if args.env not in envs:
        raise HarnessError(f"unknown environment {args.env!r}; one of: {', '.join(envs)}")
    env = envs[args.env]
    target = root / "work" / "tools" / args.env
    if env.get("runtime") in ("node", "cargo"):
        installer = _install_node if env["runtime"] == "node" else _install_cargo
        installer(root, {**env, "name": args.env}, target)
        print(f"installed {env['package']} {env['version']} into {target.relative_to(root)}")
        return 0
    subprocess.run([env["python"], "-m", "venv", "--clear", str(target)], check=True)
    if "source" in env:
        _unpack_source(env, target)
    else:
        pip = [str(target / "bin" / "python"), "-m", "pip", "install", "--quiet"]
        subprocess.run(
            [*pip, "--require-hashes", "--no-deps", "-r", str(root / env["lock"])], check=True
        )
    print(f"installed {env['package']} {env['version']} into {target.relative_to(root)}")
    return 0


def _installed(root: Path, manifest: dict[str, Any], tool: str) -> bool:
    """Whether ``tool``'s environment is installed; says so on stderr when it is not."""
    spec = manifest["tool"][tool]
    try:
        driver_argv(root, spec["env"], manifest["env"][spec["env"]], spec["driver"])
    except HarnessError as exc:
        print(f"skipped {tool}: {exc}", file=sys.stderr)
        return False
    return True


def _run(args: argparse.Namespace) -> int:
    root = find_root()
    manifest = load_manifest(root)
    tools = (
        [args.tool]
        if args.tool
        else [t for t in ADAPTERS if t in manifest["tool"] and _installed(root, manifest, t)]
    )
    if not tools:
        raise HarnessError("no tool environment is installed; run: editfidelity install <env>")
    hazards = [args.hazard] if args.hazard else None
    cells = [cell for tool in tools for cell in run_tool(root, tool, hazards)]
    if args.json:
        print(json.dumps(cells, indent=2, ensure_ascii=False))
    else:
        for c in cells:
            detail = "; ".join(c["differences"]) or c["message"].splitlines()[0][:70]
            print(f"{c['tool']:<28} {c['hazard']:<17} {c['class']:<18} {detail}")
    status = 0
    if args.check:
        committed = {(c["tool"], c["hazard"]): c for c in report.load_cells(root)}
        for c in cells:
            if committed.get((c["tool"], c["hazard"])) != c:
                print(f"differs from {report.CELLS}: {c['tool']} / {c['hazard']}", file=sys.stderr)
                status = 1
    if args.write:
        merged = report.merge(report.load_cells(root), cells, list(ADAPTERS))
        report.write_cells(root, merged)
        print(f"wrote {report.CELLS} ({len(merged)} cells)", file=sys.stderr)
    # The fixed-cell rule applies to what was just measured, not to the committed file.
    marked = {**manifest, "tool": {t: manifest["tool"][t] for t in tools}}
    if hazards is not None:
        marked["tool"] = {
            t: {**spec, "fixed": [h for h in spec.get("fixed", []) if h in hazards]}
            for t, spec in marked["tool"].items()
        }
    for problem in report.fixed_violations(cells, marked):
        print(f"FIXED CELL REGRESSED: {problem}", file=sys.stderr)
        status = 1
    return status


def _report(args: argparse.Namespace) -> int:
    root = find_root()
    manifest = load_manifest(root)
    cells = report.load_cells(root)
    text = report.render(cells, manifest)
    path = root / report.MATRIX
    if not args.check:
        path.write_text(text)
        print(f"wrote {report.MATRIX} ({len(cells)} cells)")
        return 0
    problems = (
        report.incomplete(cells)
        + report.inconsistent(cells, manifest)
        + report.fixed_violations(cells, manifest)
        + report.uncovered(cells, manifest)
    )
    if not path.exists() or path.read_text() != text:
        problems.append(f"{report.MATRIX} is stale; run: editfidelity report")
    for problem in problems:
        print(f"editfidelity: {problem}", file=sys.stderr)
    if problems:
        return 1
    fixed = sum(len(spec.get("fixed", [])) for spec in manifest["tool"].values())
    print(f"{report.MATRIX} is current: {len(cells)} cells, {fixed} fixed, all fixed cells safe")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="editfidelity")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("corpus", help="write or check corpus/manifest.json")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    p.set_defaults(func=_corpus)

    p = sub.add_parser("install", help="install a pinned tool environment into work/")
    p.add_argument("env")
    p.set_defaults(func=_install)

    p = sub.add_parser("run", help="run tools against the corpus")
    p.add_argument("--tool", choices=sorted(ADAPTERS))
    p.add_argument("--hazard", choices=sorted(HAZARDS_BY_NAME))
    p.add_argument("--json", action="store_true")
    p.add_argument(
        "--check", action="store_true", help=f"fail if any cell differs from {report.CELLS}"
    )
    p.add_argument("--write", action="store_true", help=f"store the cells in {report.CELLS}")
    p.set_defaults(func=_run)

    p = sub.add_parser("report", help=f"write {report.MATRIX} from {report.CELLS}")
    p.add_argument("--check", action="store_true", help="fail if stale or a fixed cell is unsafe")
    p.set_defaults(func=_report)

    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except HarnessError as exc:
        print(f"editfidelity: {exc}", file=sys.stderr)
        return 2


def entry_point() -> None:
    sys.exit(main())
