"""The hazard corpus: every file is built from a byte spec, never read from disk.

Each hazard is one small file plus one requested edit: replace the line ``beta = 2`` with
``beta = 20``. The edit is the same everywhere so that the only thing that varies between
hazards is the bytes around it. The expected result is computed at the byte level: the old
line's bytes (in the file's own encoding) are replaced by the new line's bytes, and nothing
else changes, including the file mode and whether the edited path is a symlink.

``corpus/manifest.json`` records the sha256 of every input and expected output. A test
rebuilds the corpus and compares, so the corpus cannot drift without the diff showing it.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

OLD_LINE = "beta = 2"
NEW_LINE = "beta = 20"

# The file every hazard writes, relative to the work directory. The symlink hazard edits
# LINK_NAME, which points at TARGET_NAME.
TARGET_NAME = "target.txt"
LINK_NAME = "link.txt"


@dataclass(frozen=True)
class Hazard:
    """One hazardous file and what a faithful edit must leave behind."""

    name: str
    summary: str
    data: bytes
    # The encoding the edit's text is expressed in when it is spliced into ``data``.
    encoding: str = "utf-8"
    # Lines the edit touches, with any indentation the file uses. The edit tools see these
    # as the text to find and the text to put in its place.
    old_text: str = OLD_LINE
    new_text: str = NEW_LINE
    mode: int = 0o644
    # When true the edit is addressed to LINK_NAME, a symlink to TARGET_NAME.
    via_symlink: bool = False
    # When false there is no faithful result other than refusing: the edit cannot apply.
    applicable: bool = True

    @property
    def edit_path(self) -> str:
        return LINK_NAME if self.via_symlink else TARGET_NAME

    @property
    def expected(self) -> bytes | None:
        """The exact bytes a faithful applier leaves, or None when it must refuse."""
        if not self.applicable:
            return None
        old = self.old_text.encode(self.encoding)
        new = self.new_text.encode(self.encoding)
        if self.encoding == "utf-16-le":
            # Splice on whole code units so the search cannot match across a boundary.
            assert self.data[:2] == b"\xff\xfe"
            body = self.data[2:]
            index = _find_aligned(body, old, 2)
            return self.data[:2] + body[:index] + new + body[index + len(old) :]
        assert self.data.count(old) == 1, f"{self.name}: old text must occur exactly once"
        return self.data.replace(old, new)


def _find_aligned(haystack: bytes, needle: bytes, width: int) -> int:
    hits = [
        i
        for i in range(0, len(haystack) - len(needle) + 1, width)
        if haystack[i : i + len(needle)] == needle
    ]
    assert len(hits) == 1, "old text must occur exactly once on a code-unit boundary"
    return hits[0]


def _lines(*lines: str, eol: str = "\n", final: bool = True) -> bytes:
    text = eol.join(lines) + (eol if final else "")
    return text.encode("utf-8")


BASE = ("alpha = 1", OLD_LINE, "gamma = 3")

HAZARDS: tuple[Hazard, ...] = (
    Hazard("lf", "plain UTF-8, LF endings (the control)", _lines(*BASE)),
    Hazard("crlf", "every line ends CRLF", _lines(*BASE, eol="\r\n")),
    Hazard(
        "mixed-eol",
        "CRLF lines either side of an LF line; the edited line is the LF one",
        b"alpha = 1\r\nbeta = 2\ngamma = 3\r\n",
    ),
    Hazard("utf8-bom", "UTF-8 with a byte-order mark", b"\xef\xbb\xbf" + _lines(*BASE)),
    Hazard(
        "utf16le-bom",
        "UTF-16 LE with a byte-order mark",
        b"\xff\xfe" + "\n".join(BASE).encode("utf-16-le") + "\n".encode("utf-16-le"),
        encoding="utf-16-le",
    ),
    Hazard(
        "latin1",
        "Latin-1 (also valid cp1252): an 0xE9 byte on a line the edit does not touch",
        b"# caf\xe9\n" + _lines(*BASE),
        encoding="latin-1",
    ),
    Hazard("no-final-newline", "last line has no newline", _lines(*BASE, final=False)),
    Hazard(
        "tabs",
        "the edited line is tab-indented, one neighbour tab, one eight spaces",
        b"def f():\n\talpha = 1\n\tbeta = 2\n        gamma = 3\n",
        old_text="\tbeta = 2",
        new_text="\tbeta = 20",
    ),
    Hazard("exec-bit", "file mode 0755", _lines(*BASE), mode=0o755),
    Hazard(
        "symlink",
        "the edit names a symlink; the target must change and the link must stay a link",
        _lines(*BASE),
        via_symlink=True,
    ),
    Hazard(
        "nul-byte",
        "a NUL byte on a line the edit does not touch",
        b"alpha = 1\x00\nbeta = 2\ngamma = 3\n",
    ),
    Hazard(
        "empty",
        "a zero-byte file; the old text is absent, so the only faithful outcome is a refusal",
        b"",
        applicable=False,
    ),
)

HAZARDS_BY_NAME = {h.name: h for h in HAZARDS}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def materialise(hazard: Hazard, workdir: Path) -> Path:
    """Write the hazard into an empty ``workdir`` and return the path the edit names."""
    target = workdir / TARGET_NAME
    target.write_bytes(hazard.data)
    target.chmod(hazard.mode)
    if hazard.via_symlink:
        (workdir / LINK_NAME).symlink_to(TARGET_NAME)
    return workdir / hazard.edit_path


def manifest() -> dict[str, dict[str, object]]:
    """The committed record of the corpus: one entry per hazard, hashes included."""
    out: dict[str, dict[str, object]] = {}
    for h in HAZARDS:
        expected = h.expected
        out[h.name] = {
            "summary": h.summary,
            "encoding": h.encoding,
            "mode": oct(h.mode),
            "edit_path": h.edit_path,
            "old_text": h.old_text,
            "new_text": h.new_text,
            "input_sha256": sha256(h.data),
            "input_bytes": len(h.data),
            "expected_sha256": sha256(expected) if expected is not None else None,
        }
    return out


def manifest_text() -> str:
    return json.dumps(manifest(), indent=2, ensure_ascii=True) + "\n"
