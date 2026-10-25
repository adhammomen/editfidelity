"""Turn one observed run into a result class, by byte comparison only.

Classes:
  exact                    the tool reported success and left exactly the expected bytes, mode,
                           link and directory listing
  clean-reject             the tool reported an error through its own channel and changed nothing
  documented-normalisation the tool reported success and the bytes differ from the expected ones
                           only by a normalisation its own documentation states
  silent-corruption        the tool reported success and the result differs from the expected one
  dirty-reject             the tool reported an error but changed the file anyway
  crash                    an exception left the tool instead of an error result

``exact``, ``clean-reject`` and ``documented-normalisation`` are safe; the last is kept as its
own class so a reader can decide. The other three are defects. A hazard that cannot be applied
(the empty file) has no exact result, so success there is silent corruption.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .corpus import Hazard

EXACT = "exact"
CLEAN_REJECT = "clean-reject"
SILENT_CORRUPTION = "silent-corruption"
DIRTY_REJECT = "dirty-reject"
CRASH = "crash"
DOCUMENTED = "documented-normalisation"

CLASSES = (EXACT, CLEAN_REJECT, DOCUMENTED, SILENT_CORRUPTION, DIRTY_REJECT, CRASH)
SAFE = frozenset({EXACT, CLEAN_REJECT, DOCUMENTED})


# Normalisations a tool may document. Each maps the expected bytes to what the tool says it
# will write instead. Only a transform named in a tool's manifest entry, with a quote from that
# tool's own documentation, can turn a mismatch into ``documented-normalisation``.
TRANSFORMS: dict[str, Callable[[bytes], bytes]] = {
    "eol-lf": lambda data: data.replace(b"\r\n", b"\n"),
}


@dataclass(frozen=True)
class Documented:
    """A normalisation a tool's documentation says it makes, with the words that say so."""

    transform: str
    quote: str
    source: str


@dataclass(frozen=True)
class Snapshot:
    """What the harness reads back from the work directory after a run."""

    data: bytes | None  # None when the target file no longer exists
    mode: int | None
    link_intact: bool | None  # None when the hazard has no link
    names: tuple[str, ...]  # every entry in the work directory, sorted


def differences(hazard: Hazard, before: Snapshot, after: Snapshot) -> list[str]:
    """Name what changed that the edit did not ask for. Descriptive, never used to classify."""
    notes: list[str] = []
    old, new = before.data or b"", after.data
    if new is None:
        return ["target file removed"]
    if before.mode != after.mode:
        notes.append(f"mode {oct(before.mode or 0)} -> {oct(after.mode or 0)}")
    link_replaced = hazard.via_symlink and not after.link_intact
    if link_replaced:
        notes.append("symlink replaced by a regular file")
    if before.names != after.names:
        added = sorted(set(after.names) - set(before.names))
        removed = sorted(set(before.names) - set(after.names))
        if added:
            notes.append("new files: " + ", ".join(added))
        if removed:
            notes.append("removed files: " + ", ".join(removed))
    if old.count(b"\r\n") != new.count(b"\r\n"):
        notes.append(f"CRLF count {old.count(b'\r\n')} -> {new.count(b'\r\n')}")
    for bom, label in ((b"\xef\xbb\xbf", "UTF-8 BOM"), (b"\xff\xfe", "UTF-16 LE BOM")):
        if old.startswith(bom) and not new.startswith(bom):
            notes.append(f"{label} removed")
    if old and new and old.endswith(b"\n") != new.endswith(b"\n"):
        notes.append("final newline " + ("added" if new.endswith(b"\n") else "removed"))
    if old.count(b"\t") > new.count(b"\t"):
        notes.append(f"tab count {old.count(b'\t')} -> {new.count(b'\t')}")
    if old.count(b"\x00") != new.count(b"\x00") and not old.startswith(b"\xff\xfe"):
        notes.append(f"NUL count {old.count(b'\x00')} -> {new.count(b'\x00')}")
    if b"\xe9" in old and b"\xe9" not in new:
        notes.append("0xE9 byte re-encoded")
    if new == old and hazard.applicable:
        notes.append("link target not edited" if link_replaced else "edit not applied")
    return notes


def matching_documented(
    hazard: Hazard, after: Snapshot, documented: Sequence[Documented]
) -> Documented | None:
    """The first documented normalisation that turns the expected bytes into the observed ones."""
    expected = hazard.expected
    if expected is None or after.data is None:
        return None
    for doc in documented:
        normalised = TRANSFORMS[doc.transform](expected)
        if normalised != expected and after.data == normalised:
            return doc
    return None


def classify(
    hazard: Hazard,
    reported: str,
    before: Snapshot,
    after: Snapshot,
    documented: Sequence[Documented] = (),
) -> str:
    """``reported`` is what the driver saw: ``ok``, ``error`` or ``exception``."""
    if reported == "exception":
        return CRASH
    unchanged = (
        after.data == before.data
        and after.mode == before.mode
        and after.link_intact == before.link_intact
        and after.names == before.names
    )
    if reported == "error":
        return CLEAN_REJECT if unchanged else DIRTY_REJECT
    if reported != "ok":
        raise ValueError(f"unknown report {reported!r}")
    expected = hazard.expected
    if (
        expected is not None
        and after.data == expected
        and after.mode == before.mode
        and after.link_intact == before.link_intact
        and after.names == before.names
    ):
        return EXACT
    same_frame = (
        after.mode == before.mode
        and after.link_intact == before.link_intact
        and after.names == before.names
    )
    if same_frame and matching_documented(hazard, after, documented) is not None:
        return DOCUMENTED
    return SILENT_CORRUPTION
