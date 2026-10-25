"""The runner-to-classifier path, measured with a stub driver instead of an upstream tool."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from editfidelity import classify as cls
from editfidelity import runner
from editfidelity.cli import main
from editfidelity.corpus import HAZARDS_BY_NAME, LINK_NAME, TARGET_NAME, materialise

TOOL = "swe-agent-str-replace-editor"  # any adapter will do; the stub ignores the edit

# Each hazard gets one scripted misbehaviour; the rest get the exact edit.
STUB = textwrap.dedent(
    """
    import json, os, sys
    from pathlib import Path

    def edit(path):
        data = path.read_bytes()
        path.write_bytes(data.replace(b"beta = 2", b"beta = 20", 1))

    def one(request):
        workdir = Path(request["workdir"])
        hazard, target = workdir.name, workdir / "target.txt"
        if hazard == "crlf":
            edit(target)
            target.write_bytes(target.read_bytes().replace(b"\\r\\n", b"\\n"))
        elif hazard == "symlink":
            link = workdir / "link.txt"
            data = link.read_bytes().replace(b"beta = 2", b"beta = 20", 1)
            link.unlink()
            link.write_bytes(data)
        elif hazard == "tabs":
            edit(target)
            (workdir / "target.txt.orig").write_bytes(b"")
        elif hazard == "exec-bit":
            target.chmod(0o644)
            return {"reported": "error", "message": "refused"}
        elif hazard == "empty":
            return {"reported": "error", "message": "no match"}
        elif hazard == "latin1":
            return {"reported": "exception", "message": "boom", "exception_type": "E"}
        else:
            edit(target)
        return {"reported": "ok", "message": "done"}

    requests = json.load(sys.stdin)["requests"]
    print(json.dumps([one(r) for r in requests]))
    """
)


def _stub_root(tmp_path: Path, driver_source: str = STUB) -> Path:
    root = tmp_path / "root"
    (root / "tools").mkdir(parents=True)
    driver = tmp_path / "stub_driver.py"
    driver.write_text(driver_source)
    (root / "tools" / "MANIFEST.toml").write_text(
        textwrap.dedent(
            f"""
            [env.stub]
            project = "stub"
            package = "stub"
            version = "0"

            [tool.{TOOL}]
            env = "stub"
            driver = "{driver}"
            """
        )
    )
    python = root / "work" / "tools" / "stub" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    return root


def test_snapshot_reads_bytes_mode_link_and_listing(tmp_path: Path) -> None:
    h = HAZARDS_BY_NAME["symlink"]
    materialise(h, tmp_path)
    before = runner.snapshot(h, tmp_path)
    assert (before.data, before.link_intact, before.names) == (h.data, True, h_names(tmp_path))
    (tmp_path / LINK_NAME).unlink()
    (tmp_path / LINK_NAME).write_bytes(b"x")
    (tmp_path / TARGET_NAME).chmod(0o600)
    (tmp_path / "extra").write_bytes(b"")
    after = runner.snapshot(h, tmp_path)
    assert after.link_intact is False
    assert after.mode == 0o600
    assert "extra" in after.names


def h_names(workdir: Path) -> tuple[str, ...]:
    return tuple(sorted(p.name for p in workdir.iterdir()))


def test_run_tool_classifies_what_the_driver_did(tmp_path: Path) -> None:
    root = _stub_root(tmp_path)
    cells = {c["hazard"]: c for c in runner.run_tool(root, TOOL)}
    assert {h: c["class"] for h, c in cells.items()} == {
        "lf": cls.EXACT,
        "crlf": cls.SILENT_CORRUPTION,
        "mixed-eol": cls.EXACT,
        "utf8-bom": cls.EXACT,
        "utf16le-bom": cls.SILENT_CORRUPTION,  # the stub's byte edit cannot match UTF-16
        "latin1": cls.CRASH,
        "no-final-newline": cls.EXACT,
        "tabs": cls.SILENT_CORRUPTION,
        "exec-bit": cls.DIRTY_REJECT,
        "symlink": cls.SILENT_CORRUPTION,
        "nul-byte": cls.EXACT,
        "empty": cls.CLEAN_REJECT,
    }
    assert cells["crlf"]["differences"] == ["CRLF count 3 -> 0"]
    assert cells["tabs"]["differences"] == ["new files: target.txt.orig"]
    assert cells["exec-bit"]["differences"] == ["mode 0o755 -> 0o644", "edit not applied"]
    assert cells["symlink"]["differences"] == [
        "symlink replaced by a regular file",
        "link target not edited",
    ]
    assert cells["lf"]["reproducer"] == f"editfidelity run --tool {TOOL} --hazard lf --json"


def test_run_skips_tools_that_are_not_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _stub_root(tmp_path)
    (root / "results").mkdir()
    (root / "results" / "cells.json").write_text("[]")
    manifest = root / "tools" / "MANIFEST.toml"
    manifest.write_text(
        manifest.read_text() + '\n[tool.goose-edit]\nenv = "absent"\ndriver = "goose_edit.rs"\n'
        '\n[env.absent]\nproject = "x"\npackage = "x"\nversion = "0"\nruntime = "cargo"\n'
    )
    monkeypatch.chdir(root)
    assert main(["run"]) == 0
    out = capsys.readouterr()
    assert "skipped goose-edit: environment 'absent' is not installed" in out.err
    assert out.out.count(TOOL) == 12
    shutil.rmtree(root / "work")
    assert main(["run"]) == 2
    assert "no tool environment is installed" in capsys.readouterr().err


def test_a_driver_that_uses_the_network_fails_the_run(tmp_path: Path) -> None:
    fetch = "import urllib.request\nurllib.request.urlopen('https://example.com', timeout=5)\n"
    root = _stub_root(tmp_path, fetch)
    with pytest.raises(runner.HarnessError, match=r"used the network: .* lookup of 'example\.com'"):
        runner.run_tool(root, TOOL, ["lf"])


def _guarded_python(code: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(runner.OFFLINE)}
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=30,
    )


def test_the_python_guard_refuses_remote_hosts_and_allows_loopback() -> None:
    remote = _guarded_python("import socket; socket.socket().connect(('192.0.2.1', 443))")
    assert remote.returncode == runner.OFFLINE_EXIT
    assert "network use refused: connect to ('192.0.2.1', 443)" in remote.stderr
    local = _guarded_python(
        "import socket\n"
        "s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen()\n"
        "socket.create_connection(s.getsockname(), 5).close(); print('ok')"
    )
    assert (local.returncode, local.stdout.strip()) == (0, "ok")


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
def test_the_node_guard_refuses_remote_hosts_and_allows_loopback() -> None:
    guard = (runner.OFFLINE / "offline.mjs").as_uri()

    def node(code: str) -> subprocess.CompletedProcess[str]:
        node_path = shutil.which("node")
        assert node_path is not None
        return subprocess.run(
            [node_path, "--import", guard, "--input-type=module", "-e", code],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

    fetched = node("await fetch('https://example.com');")
    assert fetched.returncode == runner.OFFLINE_EXIT
    assert "network use refused" in fetched.stderr
    raw = node("import net from 'node:net'; net.connect(443, '192.0.2.1');")
    assert raw.returncode == runner.OFFLINE_EXIT
    assert "connect to 192.0.2.1" in raw.stderr
    local = node(
        "import net from 'node:net';"
        "const s = net.createServer().listen(0, '127.0.0.1', () => {"
        "  net.connect(s.address().port, '127.0.0.1', function () {"
        "    console.log('ok'); this.end(); s.close(); }); });"
    )
    assert (local.returncode, local.stdout.strip()) == (0, "ok")


# Each payload must be refused before a packet leaves: names that only start like loopback,
# resolver calls other than getaddrinfo, and UDP. Targets are documentation addresses
# (192.0.2.0/24, example.com) or a name that resolves to public GitHub pages.
PYTHON_PAYLOADS = {
    "connect to a name that starts with localhost": (
        "import socket; s = socket.socket(); s.settimeout(5)\n"
        "s.connect(('localhost.github.io', 80))"
    ),
    "connect_ex to a documentation address": (
        "import socket; s = socket.socket(); s.settimeout(5); s.connect_ex(('192.0.2.1', 80))"
    ),
    "getaddrinfo of a name that starts with localhost": (
        "import socket; socket.getaddrinfo('localhost.github.io', 80)"
    ),
    "getaddrinfo of a bytes name": "import socket; socket.getaddrinfo(b'example.com', 80)",
    "gethostbyname": "import socket; socket.gethostbyname('example.com')",
    "gethostbyname_ex": "import socket; socket.gethostbyname_ex('example.com')",
    "gethostbyaddr": "import socket; socket.gethostbyaddr('192.0.2.1')",
    "getnameinfo": "import socket; socket.getnameinfo(('192.0.2.1', 80), 0)",
    "create_connection": "import socket; socket.create_connection(('192.0.2.1', 80), 5)",
    "udp sendto": (
        "import socket; s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
        "s.sendto(b'x', ('192.0.2.1', 9))"
    ),
    "udp sendto with flags": (
        "import socket; s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
        "s.sendto(b'x', 0, ('192.0.2.1', 9))"
    ),
    "udp sendmsg": (
        "import socket; s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
        "s.sendmsg([b'x'], [], 0, ('192.0.2.1', 9))"
    ),
    "the C module directly": "import _socket; _socket.getaddrinfo('example.com', 80)",
}


@pytest.mark.parametrize("code", PYTHON_PAYLOADS.values(), ids=PYTHON_PAYLOADS.keys())
def test_the_python_guard_refuses_each_way_out(code: str) -> None:
    result = _guarded_python(code)
    assert result.returncode == runner.OFFLINE_EXIT, result.stderr[-400:]
    assert "network use refused" in result.stderr


def test_the_python_guard_refuses_create_connection_before_any_lookup() -> None:
    result = _guarded_python(PYTHON_PAYLOADS["create_connection"])
    assert "network use refused: connect to ('192.0.2.1', 80)" in result.stderr


def test_the_python_guard_still_allows_loopback_by_name_and_address() -> None:
    result = _guarded_python(
        "import socket\n"
        "socket.getaddrinfo('localhost', 80); socket.getaddrinfo('::1', 80)\n"
        "socket.gethostbyname('localhost'); socket.getaddrinfo(None, 80)\n"
        "u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); u.bind(('127.0.0.1', 0))\n"
        "socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'x', u.getsockname())\n"
        "assert u.recv(1) == b'x'\n"
        "s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen()\n"
        "socket.create_connection(('localhost', s.getsockname()[1]), 5).close(); print('ok')"
    )
    assert (result.returncode, result.stdout.strip()) == (0, "ok"), result.stderr[-400:]


NODE_PAYLOADS = {
    "lookup of a name that starts with 127.": (
        "import dns from 'node:dns'; dns.lookup('127.github.io', () => {});"
    ),
    "connect to a name that starts with 127.": (
        "import net from 'node:net';"
        "net.connect({ host: '127.0.0.1.example.com', port: 80 }).on('error', () => {});"
    ),
    "connect with the port as a string": (
        "import net from 'node:net'; net.connect('80', '192.0.2.1').on('error', () => {});"
    ),
    "Socket.connect with the port as a string": (
        "import net from 'node:net';"
        "new net.Socket().connect('80', '192.0.2.1').on('error', () => {});"
    ),
    "resolveTxt": "import dns from 'node:dns'; dns.resolveTxt('example.com', () => {});",
    "resolveAny": "import dns from 'node:dns'; dns.resolveAny('example.com', () => {});",
    "reverse": "import dns from 'node:dns'; dns.reverse('192.0.2.1', () => {});",
    "lookupService": "import dns from 'node:dns'; dns.lookupService('192.0.2.1', 80, () => {});",
    "a Resolver instance": (
        "import dns from 'node:dns'; new dns.Resolver().resolve4('example.com', () => {});"
    ),
    "dns.promises.resolveTxt": (
        "import dns from 'node:dns'; await dns.promises.resolveTxt('example.com');"
    ),
    "a dns.promises Resolver instance": (
        "import dns from 'node:dns'; await new dns.promises.Resolver().resolve4('example.com');"
    ),
    "node:dns/promises": (
        "import { lookup } from 'node:dns/promises'; await lookup('example.com');"
    ),
    "udp send": (
        "import dgram from 'node:dgram';"
        "dgram.createSocket('udp4').send('x', 9, '192.0.2.1', () => {});"
    ),
    "udp send through the socket's own lookup": (
        "import dgram from 'node:dgram';"
        "const own = (host, options, done) => done(null, '192.0.2.1', 4);"
        "dgram.createSocket({ type: 'udp4', lookup: own }).send('x', 9, '192.0.2.1', () => {});"
    ),
    "udp connect": (
        "import dgram from 'node:dgram';"
        "dgram.createSocket('udp4').connect(9, '192.0.2.1', () => {});"
    ),
}


def _guarded_node(code: str) -> subprocess.CompletedProcess[str]:
    node_path = shutil.which("node")
    assert node_path is not None
    guard = (runner.OFFLINE / "offline.mjs").as_uri()
    return subprocess.run(
        [node_path, "--import", guard, "--input-type=module", "-e", code],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
@pytest.mark.parametrize("code", NODE_PAYLOADS.values(), ids=NODE_PAYLOADS.keys())
def test_the_node_guard_refuses_each_way_out(code: str) -> None:
    result = _guarded_node(code)
    assert result.returncode == runner.OFFLINE_EXIT, result.stderr[-400:]
    assert "network use refused" in result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
def test_the_node_guard_still_allows_loopback_by_name_and_address() -> None:
    result = _guarded_node(
        "import dns from 'node:dns'; import net from 'node:net'; import dgram from 'node:dgram';"
        "await dns.promises.lookup('localhost'); await dns.promises.lookup('::1');"
        "const u = dgram.createSocket('udp4');"
        "await new Promise((ok) => u.bind(0, '127.0.0.1', ok));"
        "const got = new Promise((ok) => u.once('message', ok));"
        "dgram.createSocket('udp4').send('x', u.address().port, '127.0.0.1');"
        "await got; u.close();"
        "const s = net.createServer().listen(0, '127.0.0.1', () => {"
        "  net.connect({ port: s.address().port, host: 'localhost', family: 4 }, function () {"
        "    console.log('ok'); this.end(); s.close(); process.exit(0); }); });"
    )
    assert (result.returncode, result.stdout.strip()) == (0, "ok"), result.stderr[-400:]


def test_install_of_an_unknown_environment_is_one_line_and_exit_2(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["install", "bogus"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("editfidelity: unknown environment 'bogus'; one of: ")
    assert err.count("\n") == 1
