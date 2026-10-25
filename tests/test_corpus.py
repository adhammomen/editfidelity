from __future__ import annotations

import stat
from pathlib import Path

import pytest

from editfidelity.corpus import (
    HAZARDS,
    HAZARDS_BY_NAME,
    LINK_NAME,
    TARGET_NAME,
    Hazard,
    manifest_text,
    materialise,
)

ROOT = Path(__file__).resolve().parents[1]


def test_committed_manifest_matches_the_generated_corpus() -> None:
    assert (ROOT / "corpus" / "manifest.json").read_text() == manifest_text()


def test_hazard_names_are_unique() -> None:
    assert len(HAZARDS_BY_NAME) == len(HAZARDS)


@pytest.mark.parametrize("hazard", HAZARDS, ids=lambda h: h.name)
def test_expected_differs_from_input_only_by_the_edit(hazard: Hazard) -> None:
    expected = hazard.expected
    if not hazard.applicable:
        assert expected is None
        return
    assert expected is not None
    old = hazard.old_text.encode(hazard.encoding)
    new = hazard.new_text.encode(hazard.encoding)
    # The longest common prefix and suffix must leave exactly old -> new in between.
    prefix = 0
    while hazard.data[prefix] == expected[prefix]:
        prefix += 1
    suffix = 0
    while suffix < len(hazard.data) - prefix and hazard.data[-1 - suffix] == expected[-1 - suffix]:
        suffix += 1
    changed_in = hazard.data[prefix : len(hazard.data) - suffix]
    changed_out = expected[prefix : len(expected) - suffix]
    assert changed_in in old
    assert changed_out in new
    assert len(expected) - len(hazard.data) == len(new) - len(old)
    assert expected.decode(hazard.encoding) == hazard.data.decode(hazard.encoding).replace(
        hazard.old_text, hazard.new_text
    )


def test_each_hazard_carries_its_byte_property() -> None:
    h = HAZARDS_BY_NAME
    assert h["crlf"].data.count(b"\r\n") == 3
    assert h["mixed-eol"].data.count(b"\r\n") == 2 and b"beta = 2\n" in h["mixed-eol"].data
    assert h["utf8-bom"].data.startswith(b"\xef\xbb\xbf")
    assert h["utf16le-bom"].data.startswith(b"\xff\xfe")
    assert b"\xe9" in h["latin1"].data
    with pytest.raises(UnicodeDecodeError):
        h["latin1"].data.decode("utf-8")
    assert not h["no-final-newline"].data.endswith(b"\n")
    assert b"\tbeta = 2" in h["tabs"].data and b"        gamma" in h["tabs"].data
    assert h["exec-bit"].mode == 0o755
    assert h["symlink"].via_symlink
    assert b"\x00" in h["nul-byte"].data
    assert h["empty"].data == b""


def test_utf16_expected_is_spliced_on_code_units() -> None:
    hazard = HAZARDS_BY_NAME["utf16le-bom"]
    assert hazard.expected is not None
    assert hazard.expected[2:].decode("utf-16-le") == "alpha = 1\nbeta = 20\ngamma = 3\n"


def test_materialise_writes_bytes_mode_and_link(tmp_path: Path) -> None:
    for hazard in HAZARDS:
        workdir = tmp_path / hazard.name
        workdir.mkdir()
        path = materialise(hazard, workdir)
        target = workdir / TARGET_NAME
        assert target.read_bytes() == hazard.data
        assert stat.S_IMODE(target.stat().st_mode) == hazard.mode
        if hazard.via_symlink:
            assert path == workdir / LINK_NAME
            assert str(path.readlink()) == TARGET_NAME
        else:
            assert path == target
