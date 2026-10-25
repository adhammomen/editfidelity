from __future__ import annotations

from editfidelity.adapters import (
    ADAPTERS,
    aider_editblock_edit,
    aider_udiff_edit,
    apply_patch_edit,
    cline_apply_patch_edit,
    cline_editor_edit,
    str_replace_edit,
    visible_lines,
)
from editfidelity.corpus import HAZARDS_BY_NAME


def test_the_model_view_has_no_carriage_returns_or_bom() -> None:
    assert visible_lines(HAZARDS_BY_NAME["crlf"]) == ["alpha = 1", "beta = 2", "gamma = 3"]
    assert visible_lines(HAZARDS_BY_NAME["utf8-bom"])[0] == "alpha = 1"


def test_apply_patch_edit_is_the_documented_shape() -> None:
    patch = apply_patch_edit(HAZARDS_BY_NAME["crlf"])["patch"]
    assert patch == (
        "*** Begin Patch\n*** Update File: target.txt\n@@\n"
        " alpha = 1\n-beta = 2\n+beta = 20\n gamma = 3\n*** End Patch"
    )


def test_apply_patch_edit_keeps_indentation_and_names_the_link() -> None:
    tabs = apply_patch_edit(HAZARDS_BY_NAME["tabs"])["patch"]
    assert "\n-\tbeta = 2\n+\tbeta = 20\n         gamma = 3\n" in tabs
    assert "*** Update File: link.txt" in apply_patch_edit(HAZARDS_BY_NAME["symlink"])["patch"]


def test_str_replace_edit_names_only_the_unique_line() -> None:
    edit = str_replace_edit(HAZARDS_BY_NAME["tabs"])
    assert edit == {
        "command": "str_replace",
        "path": "target.txt",
        "old_str": "\tbeta = 2",
        "new_str": "\tbeta = 20",
    }


def test_aider_editblock_reply_is_the_prompted_shape() -> None:
    edit = aider_editblock_edit(HAZARDS_BY_NAME["crlf"])
    assert edit["format"] == "diff"
    assert edit["reply"] == (
        "target.txt\n```\n<<<<<<< SEARCH\nalpha = 1\nbeta = 2\ngamma = 3\n=======\n"
        "alpha = 1\nbeta = 20\ngamma = 3\n>>>>>>> REPLACE\n```\n"
    )


def test_aider_udiff_reply_has_no_line_numbers() -> None:
    edit = aider_udiff_edit(HAZARDS_BY_NAME["symlink"])
    assert edit["format"] == "udiff"
    assert edit["reply"] == (
        "```diff\n--- link.txt\n+++ link.txt\n@@ ... @@\n"
        " alpha = 1\n-beta = 2\n+beta = 20\n gamma = 3\n```\n"
    )


def test_every_adapter_has_a_manifest_entry() -> None:
    import tomllib
    from pathlib import Path

    manifest = tomllib.loads((Path(__file__).parents[1] / "tools" / "MANIFEST.toml").read_text())
    assert set(ADAPTERS) == set(manifest["tool"])
    for spec in manifest["tool"].values():
        assert spec["env"] in manifest["env"]
        for doc in spec.get("documented", []):
            assert doc["quote"] and doc["source"]


def test_swe_agent_takes_the_same_str_replace_call_as_file_editor() -> None:
    swe = ADAPTERS["swe-agent-str-replace-editor"]
    assert swe.build_edit is str_replace_edit
    assert not swe.has_agent_step


def test_cline_tools_take_their_own_field_names() -> None:
    assert cline_editor_edit(HAZARDS_BY_NAME["tabs"]) == {
        "path": "target.txt",
        "old_text": "\tbeta = 2",
        "new_text": "\tbeta = 20",
    }
    crlf = HAZARDS_BY_NAME["crlf"]
    assert cline_apply_patch_edit(crlf) == {"input": apply_patch_edit(crlf)["patch"]}


def test_node_environments_pin_a_node_major_and_a_lockfile() -> None:
    import tomllib
    from pathlib import Path

    root = Path(__file__).parents[1]
    manifest = tomllib.loads((root / "tools" / "MANIFEST.toml").read_text())
    for env in manifest["env"].values():
        if env.get("runtime") == "node":
            assert isinstance(env["node_major"], int)
            lock = (root / env["lock"] / "package-lock.json").read_text()
            assert f'"integrity": "{env["integrity"]}"' in lock
