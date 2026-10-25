from __future__ import annotations

import pytest

from editfidelity import classify as cls
from editfidelity.corpus import HAZARDS_BY_NAME, Hazard

NAMES = ("target.txt",)


def snap(data: bytes | None, mode: int = 0o644, link: bool | None = None) -> cls.Snapshot:
    return cls.Snapshot(data=data, mode=mode, link_intact=link, names=NAMES)


def verdict(hazard: Hazard, reported: str, after: cls.Snapshot) -> str:
    before = snap(hazard.data, hazard.mode, True if hazard.via_symlink else None)
    return cls.classify(hazard, reported, before, after)


def test_exact_needs_expected_bytes_mode_and_link() -> None:
    h = HAZARDS_BY_NAME["crlf"]
    assert verdict(h, "ok", snap(h.expected)) == cls.EXACT
    assert verdict(h, "ok", snap(h.expected, mode=0o600)) == cls.SILENT_CORRUPTION
    link = HAZARDS_BY_NAME["symlink"]
    assert verdict(link, "ok", snap(link.expected, link=True)) == cls.EXACT
    assert verdict(link, "ok", snap(link.expected, link=False)) == cls.SILENT_CORRUPTION


def test_success_with_other_bytes_is_silent_corruption() -> None:
    h = HAZARDS_BY_NAME["crlf"]
    lf = HAZARDS_BY_NAME["lf"].expected
    assert verdict(h, "ok", snap(lf)) == cls.SILENT_CORRUPTION
    # Reporting success while changing nothing is also a lie about the file.
    assert verdict(h, "ok", snap(h.data)) == cls.SILENT_CORRUPTION


def test_rejects_are_clean_only_when_nothing_changed() -> None:
    h = HAZARDS_BY_NAME["latin1"]
    assert verdict(h, "error", snap(h.data)) == cls.CLEAN_REJECT
    assert verdict(h, "error", snap(b"")) == cls.DIRTY_REJECT


def test_an_escaped_exception_is_a_crash_whatever_the_bytes() -> None:
    h = HAZARDS_BY_NAME["latin1"]
    assert verdict(h, "exception", snap(h.data)) == cls.CRASH


def test_empty_file_success_is_never_exact() -> None:
    h = HAZARDS_BY_NAME["empty"]
    assert verdict(h, "ok", snap(b"")) == cls.SILENT_CORRUPTION
    assert verdict(h, "error", snap(b"")) == cls.CLEAN_REJECT


def test_differences_name_the_lost_property() -> None:
    h = HAZARDS_BY_NAME["crlf"]
    lf = HAZARDS_BY_NAME["lf"].expected
    notes = cls.differences(h, snap(h.data), snap(lf))
    assert notes == ["CRLF count 3 -> 0"]
    bom = HAZARDS_BY_NAME["utf8-bom"]
    assert "UTF-8 BOM removed" in cls.differences(bom, snap(bom.data), snap(bom.data[3:]))


LF_ONLY = cls.Documented("eol-lf", "writes LF", "the tool's docs")


def test_documented_normalisation_needs_the_named_transform_exactly() -> None:
    h = HAZARDS_BY_NAME["crlf"]
    before = snap(h.data)
    lf = HAZARDS_BY_NAME["lf"].expected
    assert cls.classify(h, "ok", before, snap(lf), [LF_ONLY]) == cls.DOCUMENTED
    # Without the tool's own words the same bytes are corruption.
    assert cls.classify(h, "ok", before, snap(lf), []) == cls.SILENT_CORRUPTION
    # The transform covers line endings only: an unapplied edit is still corruption.
    assert cls.classify(h, "ok", before, snap(h.data), [LF_ONLY]) == cls.SILENT_CORRUPTION
    # And the frame must hold: a lost mode is not excused by a line-ending note.
    assert cls.classify(h, "ok", before, snap(lf, mode=0o600), [LF_ONLY]) == cls.SILENT_CORRUPTION


def test_documented_transform_that_changes_nothing_cannot_excuse_anything() -> None:
    h = HAZARDS_BY_NAME["no-final-newline"]
    assert h.expected is not None
    added = h.expected + b"\n"
    assert cls.classify(h, "ok", snap(h.data), snap(added), [LF_ONLY]) == cls.SILENT_CORRUPTION
    assert cls.matching_documented(h, snap(h.expected), [LF_ONLY]) is None


def test_exact_needs_the_directory_listing_unchanged() -> None:
    h = HAZARDS_BY_NAME["lf"]
    before = snap(h.data)
    extra = cls.Snapshot(data=h.expected, mode=0o644, link_intact=None, names=(*NAMES, "x.orig"))
    assert cls.classify(h, "ok", before, extra) == cls.SILENT_CORRUPTION
    assert cls.differences(h, before, extra) == ["new files: x.orig"]


def test_a_reject_that_changes_mode_link_or_listing_is_dirty() -> None:
    h = HAZARDS_BY_NAME["symlink"]
    before = snap(h.data, link=True)
    assert cls.classify(h, "error", before, snap(h.data, link=True)) == cls.CLEAN_REJECT
    assert cls.classify(h, "error", before, snap(h.data, mode=0o600, link=True)) == (
        cls.DIRTY_REJECT
    )
    assert cls.classify(h, "error", before, snap(h.data, link=False)) == cls.DIRTY_REJECT
    listed = cls.Snapshot(data=h.data, mode=0o644, link_intact=True, names=())
    assert cls.classify(h, "error", before, listed) == cls.DIRTY_REJECT


def test_an_unknown_report_is_refused() -> None:
    h = HAZARDS_BY_NAME["lf"]
    with pytest.raises(ValueError, match="unknown report"):
        verdict(h, "maybe", snap(h.expected))


def test_a_replaced_link_says_where_the_edit_went() -> None:
    h = HAZARDS_BY_NAME["symlink"]
    notes = cls.differences(h, snap(h.data, link=True), snap(h.data, link=False))
    assert notes == ["symlink replaced by a regular file", "link target not edited"]
