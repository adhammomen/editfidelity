from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any

import pytest

from editfidelity import classify as cls
from editfidelity import report
from editfidelity.cli import main
from editfidelity.runner import load_manifest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cells() -> list[dict[str, Any]]:
    return report.load_cells(ROOT)


@pytest.fixture
def manifest() -> dict[str, Any]:
    return load_manifest(ROOT)


def test_committed_matrix_is_rendered_from_committed_cells(
    cells: list[dict[str, Any]], manifest: dict[str, Any]
) -> None:
    assert (ROOT / report.MATRIX).read_text() == report.render(cells, manifest)


def test_every_committed_cell_carries_its_reproducer_and_hashes(
    cells: list[dict[str, Any]],
) -> None:
    assert report.incomplete(cells) == []


def test_every_fixed_cell_is_safe(cells: list[dict[str, Any]], manifest: dict[str, Any]) -> None:
    assert report.fixed_violations(cells, manifest) == []


def test_a_fixed_cell_that_turns_silent_is_a_violation(
    cells: list[dict[str, Any]], manifest: dict[str, Any]
) -> None:
    broken = copy.deepcopy(cells)
    cell = next(c for c in broken if (c["tool"], c["hazard"]) == ("aider-udiff", "latin1"))
    assert "latin1" in manifest["tool"]["aider-udiff"]["fixed"]
    cell["class"] = cls.SILENT_CORRUPTION
    assert report.fixed_violations(broken, manifest) == [
        "aider-udiff / latin1: marked fixed but is silent-corruption"
    ]


def test_a_fixed_cell_that_is_missing_is_a_violation(
    cells: list[dict[str, Any]], manifest: dict[str, Any]
) -> None:
    fewer = [c for c in cells if (c["tool"], c["hazard"]) != ("aider-udiff", "tabs")]
    assert report.fixed_violations(fewer, manifest) == [
        f"aider-udiff / tabs: marked fixed but not in {report.CELLS}"
    ]


def test_a_cell_without_reproducer_or_observed_hash_is_incomplete(
    cells: list[dict[str, Any]],
) -> None:
    cell = copy.deepcopy(next(c for c in cells if c["class"] == cls.SILENT_CORRUPTION))
    del cell["reproducer"]
    cell["observed_sha256"] = None
    assert report.incomplete([cell]) == [
        f"{cell['tool']} / {cell['hazard']}: missing reproducer, observed_sha256"
    ]


def test_merge_replaces_by_tool_and_hazard_and_keeps_corpus_order(
    cells: list[dict[str, Any]],
) -> None:
    tools = list(dict.fromkeys(c["tool"] for c in cells))
    new = copy.deepcopy([c for c in cells if c["tool"] == tools[0]][::-1])
    for c in new:
        c["message"] = "remeasured"
    merged = report.merge(cells, new, tools)
    assert [(c["tool"], c["hazard"]) for c in merged] == [(c["tool"], c["hazard"]) for c in cells]
    assert {c["message"] for c in merged if c["tool"] == tools[0]} == {"remeasured"}


def _copy_root(tmp_path: Path) -> Path:
    for rel in ("tools/MANIFEST.toml", str(report.CELLS), str(report.MATRIX)):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    return tmp_path


def test_report_check_is_green_on_the_committed_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(_copy_root(tmp_path))
    assert main(["report", "--check"]) == 0


def test_report_check_goes_red_when_a_fixed_cell_regresses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _copy_root(tmp_path)
    monkeypatch.chdir(root)
    cells = report.load_cells(root)
    cell = next(c for c in cells if (c["tool"], c["hazard"]) == ("openhands-file-editor", "tabs"))
    cell["class"] = cls.SILENT_CORRUPTION
    report.write_cells(root, cells)
    assert main(["report"]) == 0  # regenerate so staleness is not what fails
    assert main(["report", "--check"]) == 1
    assert "openhands-file-editor / tabs: marked fixed but is silent-corruption" in (
        capsys.readouterr().err
    )


def test_report_check_goes_red_when_the_matrix_is_edited_by_hand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _copy_root(tmp_path)
    monkeypatch.chdir(root)
    matrix = root / report.MATRIX
    matrix.write_text(matrix.read_text().replace("**silent-corruption**", "exact", 1))
    assert main(["report", "--check"]) == 1


def test_every_pinned_release_names_its_pin_and_notes_reach_the_matrix(
    cells: list[dict[str, Any]], manifest: dict[str, Any]
) -> None:
    text = report.render(cells, manifest)
    assert "npm lockfile; tarball integrity `sha512-8itKxSkfy5XEGXXw…`" in text
    assert "git `b36eb94b2627`" in text
    assert "- `cline-apply-patch`: `mixed-eol` is intended upstream" in text


def test_a_node_environment_on_the_wrong_major_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil as shutil_module
    import subprocess

    from editfidelity import runner

    monkeypatch.setattr(shutil_module, "which", lambda _: "/bin/true")

    class Done:
        stdout = "v20.1.0\n"

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Done())
    with pytest.raises(runner.HarnessError, match=r"pinned to 22\.x"):
        runner.node_binary({"node_major": 22})


def test_committed_cells_follow_from_their_own_hashes(
    cells: list[dict[str, Any]], manifest: dict[str, Any]
) -> None:
    assert report.inconsistent(cells, manifest) == []


def test_report_check_goes_red_on_a_class_its_hashes_contradict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A defect relabelled safe by hand and added to the fixed list: the fixed-cell rule alone
    # would pass it, because it reads only the stored class.
    root = _copy_root(tmp_path)
    monkeypatch.chdir(root)
    cells = report.load_cells(root)
    cell = next(
        c for c in cells if (c["tool"], c["hazard"]) == ("openhands-file-editor", "mixed-eol")
    )
    cell.update({"class": cls.EXACT, "differences": []})
    report.write_cells(root, cells)
    manifest_path = root / "tools" / "MANIFEST.toml"
    text = manifest_path.read_text()
    marker = "[tool.openhands-file-editor]"
    head, tail = text.split(marker)
    tail = tail.replace('fixed = ["lf"', 'fixed = ["mixed-eol", "lf"', 1)
    manifest_path.write_text(head + marker + tail)
    assert main(["report"]) == 0
    assert report.fixed_violations(cells, load_manifest(root)) == []
    assert main(["report", "--check"]) == 1
    assert "openhands-file-editor / mixed-eol: exact but the observed bytes are not the" in (
        capsys.readouterr().err
    )


def test_inconsistent_names_each_contradiction(
    cells: list[dict[str, Any]], manifest: dict[str, Any]
) -> None:
    pick = {(c["tool"], c["hazard"]): copy.deepcopy(c) for c in cells}
    reject = pick[("goose-edit", "latin1")]
    reject["observed_sha256"] = reject["expected_sha256"]
    lie = pick[("goose-edit", "lf")]
    lie["input_sha256"] = "0" * 64
    crash = pick[("openhands-apply-patch", "latin1")]
    crash.update({"class": cls.CRASH, "reported": "error"})
    doc = pick[("aider-udiff", "crlf")]
    doc["documented"] = {**doc["documented"], "quote": "we always write LF"}
    silent = pick[("swe-agent-str-replace-editor", "tabs")]
    silent.update({"differences": [], "observed_sha256": silent["expected_sha256"]})
    problems = report.inconsistent([reject, lie, crash, doc, silent], manifest)
    assert problems == [
        "goose-edit / latin1: clean-reject but the file changed",
        "goose-edit / lf: input_sha256 is not the corpus file's",
        "openhands-apply-patch / latin1: crash but the tool reported 'error'",
        "aider-udiff / crlf: documented-normalisation without a matching manifest entry",
        "swe-agent-str-replace-editor / tabs: silent-corruption with nothing recorded as changed",
    ]


def test_every_tool_and_hazard_is_measured_and_every_safe_cell_is_fixed(
    cells: list[dict[str, Any]], manifest: dict[str, Any]
) -> None:
    assert report.uncovered(cells, manifest) == []


def test_a_missing_defect_cell_and_an_unlisted_safe_cell_are_named(
    cells: list[dict[str, Any]], manifest: dict[str, Any]
) -> None:
    fewer = [c for c in cells if (c["tool"], c["hazard"]) != ("cline-editor", "latin1")]
    unlisted = copy.deepcopy(manifest)
    unlisted["tool"]["openhands-apply-patch"]["fixed"].remove("lf")
    extra = copy.deepcopy(cells[0])
    extra["tool"] = "not-a-tool"
    assert report.uncovered([*fewer, extra, cells[1]], unlisted) == [
        "openhands-apply-patch / lf: exact but not marked fixed",
        f"cline-editor / latin1: not in {report.CELLS}",
        f"not-a-tool / {extra['hazard']}: tool is not in the manifest",
        f"{report.CELLS} holds 1 duplicate cell(s)",
    ]


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        ("drop a defect cell", f"cline-editor / latin1: not in {report.CELLS}"),
        ("unlist a safe cell", "openhands-apply-patch / lf: exact but not marked fixed"),
    ],
)
def test_report_check_goes_red_on_a_missing_or_unlisted_cell(
    edit: str,
    expected: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _copy_root(tmp_path)
    monkeypatch.chdir(root)
    if edit == "drop a defect cell":
        cells = report.load_cells(root)
        report.write_cells(
            root, [c for c in cells if (c["tool"], c["hazard"]) != ("cline-editor", "latin1")]
        )
    else:
        path = root / "tools" / "MANIFEST.toml"
        text = path.read_text()
        path.write_text(text.replace('fixed = ["lf", ', "fixed = [", 1))
        assert "lf" not in load_manifest(root)["tool"]["openhands-apply-patch"]["fixed"]
    assert main(["report"]) == 0  # regenerate so staleness is not what fails
    assert main(["report", "--check"]) == 1
    assert expected in capsys.readouterr().err
