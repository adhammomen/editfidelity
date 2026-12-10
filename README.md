# editfidelity

Byte-fidelity regression suite for the edit tools coding agents ship. Each tool gets the same
one-line edit (`beta = 2` → `beta = 20`) on twelve hazard files, and the result is compared
**byte for byte** with the expected output: line endings, BOM, encoding, final newline, tabs,
file mode and symlinks must survive an edit that did not ask to change them. Eight appliers
from five projects, driven directly with no model, no API key and no network: a guard in every
Python and Node driver process fails the run on any lookup, connection or datagram that is not
loopback.

<!-- BEGIN matrix -->
| hazard | `openhands-apply-patch` | `openhands-file-editor` | `aider-editblock` | `aider-udiff` | `swe-agent-str-replace-editor` | `cline-editor` | `cline-apply-patch` | `goose-edit` |
|---|---|---|---|---|---|---|---|---|
| `lf` | exact | exact | exact | exact | exact | exact | exact | exact |
| `crlf` | exact | exact | documented-normalisation | documented-normalisation | **silent-corruption** † | exact | exact | exact |
| `mixed-eol` | **silent-corruption** † | **silent-corruption** † | documented-normalisation | documented-normalisation | **silent-corruption** † | exact | **silent-corruption** † | exact |
| `utf8-bom` | clean-reject | exact | clean-reject | exact | exact | exact | exact | exact |
| `utf16le-bom` | clean-reject | exact | **silent-corruption** † | clean-reject | clean-reject | clean-reject | clean-reject | clean-reject |
| `latin1` | clean-reject | exact | **silent-corruption** † | clean-reject | exact | **silent-corruption** † | **silent-corruption** † | clean-reject |
| `no-final-newline` | exact | exact | **silent-corruption** † | **silent-corruption** † | exact | exact | exact | exact |
| `tabs` | exact | exact | exact | exact | **silent-corruption** † | exact | exact | exact |
| `exec-bit` | exact | exact | exact | exact | exact | exact | exact | exact |
| `symlink` | exact | exact | exact | exact | exact | exact | exact | exact |
| `nul-byte` | exact | exact | exact | exact | exact | exact | exact | exact |
| `empty` | clean-reject | clean-reject | clean-reject | clean-reject | clean-reject | clean-reject | clean-reject | clean-reject |
<!-- END matrix -->

Defects are in bold. † marks a cell that is not in the tool's fixed list (see
[The regression rule](#the-regression-rule)). The two `aider-editblock` cells on `utf16le-bom`
and `latin1` leave the file untouched: the error goes to the terminal, not to the model, and
aider reports the edit as made. Every cell, with the tool's own message, the
observed sha256 and a one-line reproducer, is in [results/cells.json](results/cells.json).
[results/matrix.md](results/matrix.md) is generated from it: the matrix, per-tool counts, the
pinned releases, and the message and observed sha256 of each cell that is not `exact` or
`clean-reject`.

## What the classes mean

| class | the tool said | the file |
|---|---|---|
| `exact` | success | byte-identical to the expected output; mode, symlink and directory listing unchanged |
| `clean-reject` | an error, through its own error channel | unchanged |
| `documented-normalisation` | success | differs only by a normalisation the tool's own documentation states (quoted in the matrix notes) |
| `silent-corruption` | success | something the edit did not ask for changed, or the edit was not made |
| `dirty-reject` | an error | changed anyway |
| `crash` | nothing: an exception left the tool instead of an error result | usually unchanged |

`exact`, `clean-reject` and `documented-normalisation` are safe; the last is kept as its own
class so a reader can decide. `silent-corruption`, `dirty-reject` and `crash` are defects. A
`crash` is only a crash if the exception escapes the tool's own error channel; where the host
agent converts it into an error the model sees, the matrix notes say so.

## What it found, on the pinned releases (measured 2026-12-10)

Every pin is the newest release on that date. aider and SWE-agent had no newer release than
the first measurement (2026-09-27) and re-measure byte-identically.

- **OpenHands** (openhands-tools 1.68.0): `apply_patch` and `file_editor` both rewrite a file
  with mixed line endings and report success: `apply_patch` keeps CRLF only for a file whose
  every line ending is CRLF, so the mixed file becomes LF, and `file_editor` follows the first
  line, so it becomes all CRLF. Since 1.49.6, both keep a CRLF file CRLF, `apply_patch` rejects
  Latin-1 and UTF-16 files through its own error channel instead of letting
  `UnicodeDecodeError` escape, and `file_editor` edits through a symlink to its target instead
  of replacing the link with a regular file.
- **aider** (aider-chat 0.86.2): both formats add a final newline to a file that had none.
  Many tools apply that convention on purpose; it is a defect here only because the edit did
  not ask for it. The edit-block format, on a file it cannot decode, prints the error to the
  terminal only and the model is told nothing. aider itself never puts such a file in front of
  the model: building the prompt drops it from the chat (`aider/coders/base_coder.py:604`), so
  this defect is reachable only when a model edits a file it was never shown. CRLF → LF is
  documented (`--line-endings`, default platform).
- **SWE-agent** (SWE-agent 1.1.0): `str_replace_editor` rewrites CRLF to LF, and expands every
  tab in the file to spaces, including lines the edit did not touch.
- **cline** (@cline/core 0.2.2): `editor` and `apply_patch` decode a Latin-1 file as UTF-8 and
  write it back with U+FFFD in place of the undecodable byte. `apply_patch` makes a mixed-EOL
  file uniformly CRLF; upstream intends this, but neither the model nor the user documentation
  is told, so it stays `silent-corruption` with the upstream statement quoted in the notes.
- **goose** (goose 1.63.0): `edit` is exact or a clean reject on every hazard.

## Quickstart

Checking the committed results needs Python 3.12 and git (the tests read `git ls-files`):

```sh
git clone https://github.com/adhammomen/editfidelity
cd editfidelity
python3.12 -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements-dev.txt
pip install --no-deps --no-build-isolation -e .
editfidelity corpus --check   # the hazard files still match their byte specs
editfidelity report --check   # results/matrix.md is current and every fixed cell is safe
pytest
```

Measuring a tool yourself installs its pinned release into the git-ignored `work/` directory
(network is needed for the install only), then drives it. The Python tools need `python3.12`
on PATH, cline needs Node 22.x, and goose needs cargo with rustup, which fetches goose's pinned
toolchain; a cold goose build takes 10 to 20 minutes.

```sh
editfidelity install openhands        # also: aider, swe-agent, cline (Node 22), goose (cargo)
editfidelity run --tool openhands-apply-patch
editfidelity run --tool openhands-apply-patch --hazard crlf --json   # one cell, full detail
editfidelity run --check              # re-measure every installed tool; compare with results/
                                      # (tools not installed are named on stderr and skipped)
```

`run` exits non-zero when a cell in a tool's fixed list is no longer safe. `run --write` stores
new cells in `results/cells.json`; `editfidelity report` regenerates the matrix from it.

## Exact versions

| tool | project | release | pinned by |
|---|---|---|---|
| `openhands-apply-patch`, `openhands-file-editor` | OpenHands software-agent-sdk | openhands-tools 1.68.0 | wheel sha256 in `tools/MANIFEST.toml`; hashed lock `tools/locks/openhands.txt` |
| `aider-editblock`, `aider-udiff` | aider | aider-chat 0.86.2 | wheel sha256; hashed lock `tools/locks/aider.txt` |
| `swe-agent-str-replace-editor` | SWE-agent | SWE-agent 1.1.0 | tag commit `0f3acafacabc` and release archive sha256 |
| `cline-editor`, `cline-apply-patch` | cline | @cline/core 0.2.2 | npm lockfile `tools/locks/cline/package-lock.json` (integrity hashes) |
| `goose-edit` | goose | goose 1.63.0 | tag commit `b36eb94b2627` and archive sha256; built with `cargo --locked` |

No upstream source is committed. Each tool runs in its own environment; the corpus, the
classifier and the report have no runtime dependencies.

## How it works

- **Corpus.** Twelve hazard files are generated from byte specs in
  [src/editfidelity/corpus.py](src/editfidelity/corpus.py) and checked against the sha256s in
  [corpus/manifest.json](corpus/manifest.json), so the corpus cannot drift.
- **Edit.** Each tool gets the edit in its native format (a `str_replace`, a V4A patch, a
  SEARCH/REPLACE block, a unified diff), written from the decoded, BOM-free text a model would
  see after viewing the file (aider shows no text for a file it cannot decode; see its bullet
  above).
- **Driver.** A small driver per project calls the tool's own entry point in the tool's pinned
  environment (Python, Node or a Rust binary linked against the release) and returns what the
  tool said and whether an exception escaped.
- **Oracle.** The bytes, mode, symlink and directory listing after the edit are compared with
  the expected output, and the cell is classified. The full rules are in
  [DESIGN.md](DESIGN.md).

## The regression rule

Every cell that is safe on the pinned release is listed under `fixed` in
[tools/MANIFEST.toml](tools/MANIFEST.toml) (84 of 96). A fixed cell must stay safe: `run`
and `report --check` fail on a fixed cell that becomes `silent-corruption`, `dirty-reject` or
`crash`. `report --check` also fails on a (tool, hazard) pair with no cell and on a safe cell
missing from `fixed`, and recomputes each cell's class from its own hashes, differences and
report, so a class edited by hand in `results/cells.json` does not pass. A cell whose class and
observed sha256 are both edited by hand does pass it: `report --check` runs without the tools,
so `run --check`, which re-measures every cell, is the backstop, and CI does not run it.
Bumping a tool's pin and re-running is how a regression in a new release shows up; fixing a
defect upstream and adding the cell to `fixed` is how the fix stays fixed. Two full runs over all eight tools produce byte-identical JSON.

## Limitations

- **Only the entry point it drives.** An agent may read, lint or format around its applier; a
  cell describes the named entry point, not every route to the disk. cline's VS Code
  extension, which saves through the editor host, is not measured; its SDK tools are.
- **Linux only.** Mode and symlink cells mean POSIX semantics.
- **Bytes, mode, symlink and listing only.** Whether a tool rewrites the file in place or
  replaces its inode is not recorded, so broken hard links and lost extended attributes or
  ACLs do not show.
- **The goose driver is a Rust binary** and has no in-process network guard; it made no
  `connect()` call when traced with `strace -f -e trace=connect`. The same holds for any native
  binary a tool spawns: the guard lives inside the Python and Node processes, not around them.
- **One edit shape.** A one-line replacement in the middle of a small file. Multi-hunk
  patches, edits at offset 0 or at EOF, and large files are not covered.
- **It does not judge the edit.** Whether a model's edit was the right one is a different
  question; this asks only whether the tool applied it without touching anything else.
- **Behaviour is version-specific.** Every result names the release it was measured on.

## Development

The test suite (107 tests) covers the corpus, the classifier, the runner (with a stub driver),
the network guards, the adapters, the report and this README: its matrix must equal the
rendered one, and its figures must match the suite and the package metadata.

```sh
ruff check . && ruff format --check .
mypy
pytest
```

## Status

`adhammomen` in the quickstart's clone URL and in `pyproject.toml` is a placeholder; it is filled
in with the publishing account at the push.

Developed privately; published as a single squashed commit.

## License

MIT; see [LICENSE](LICENSE).
