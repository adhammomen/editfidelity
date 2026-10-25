# editfidelity — design

## The question

A coding agent edits files through its own "apply edit" code: a patch applier, a
search-and-replace tool, a line editor. Whatever the model asks for, every byte it did not
ask to change must stay the same. That covers line terminators, byte-order marks, the
encoding, the final newline, indentation characters, the file mode, and whether the path is a
symlink. editfidelity asks one narrow question of each shipped applier, per release: **given a
correct edit, does the file come back byte for byte as it should?**

## What it is not

- It does not judge models. The edit is fixed and correct, written the way a model would write
  it after viewing the file (decoded text, no `\r`, no BOM). A model is never called.
- It does not judge whether an edit *should* be made, or whether the agent picked the right
  place. Location misapplication of diff formats and model ability to apply diffs are studied
  elsewhere (see "Related work").
- It does not measure speed, token cost or fuzzy-match quality, except as far as a fuzzy match
  changes bytes the edit did not cover.

## The oracle

The corpus (`src/editfidelity/corpus.py`) is twelve small files, each built in code from a
byte literal, plus one edit: replace the line `beta = 2` with `beta = 20`. The expected
output is computed at the byte level. The old line's bytes, in the file's own encoding, are
replaced by the new line's bytes. Nothing else changes: not the mode, not the symlink, and no
new files appear in the directory. `corpus/manifest.json` records the sha256 of every input
and expected output. A test rebuilds the corpus and compares it to that file, so the corpus
cannot drift unnoticed. Corpus files are never committed as files, which keeps git's own
line-ending handling out of the picture.

| hazard | bytes that must survive |
|---|---|
| `lf` | none; this is the control |
| `crlf` | every `\r\n` |
| `mixed-eol` | CRLF lines either side of the edited LF line |
| `utf8-bom` | `EF BB BF` at offset 0 |
| `utf16le-bom` | `FF FE` and UTF-16 LE code units throughout |
| `latin1` | an `0xE9` byte on another line (valid Latin-1 and cp1252, invalid UTF-8) |
| `no-final-newline` | the absence of a final `\n` |
| `tabs` | the tab on the edited line; a tab-indented and a space-indented neighbour |
| `exec-bit` | mode `0755` |
| `symlink` | `link.txt` stays a symlink to `target.txt`; the target changes |
| `nul-byte` | a `\x00` on another line |
| `empty` | a zero-byte file. The old text is absent, so the only faithful outcome is a refusal |

## Result classes

Each run of one tool on one hazard is a **cell**. The class is decided only by what the tool
reported and by the bytes, mode, link and directory listing read back afterwards
(`src/editfidelity/classify.py`):

| class | meaning | safe? |
|---|---|---|
| `exact` | reported success; bytes, mode, link and listing are exactly as expected | yes |
| `clean-reject` | reported an error through the tool's own channel; nothing changed | yes |
| `documented-normalisation` | the change is one the tool's documentation says it makes; the quote is kept with the cell | yes, but labelled |
| `silent-corruption` | reported success; the result differs from the expected one (including "success" with no change) | no |
| `dirty-reject` | reported an error, but changed something anyway | no |
| `crash` | an exception left the tool instead of an error result | no |

"The tool's own channel" is the tool's result type: an OpenHands observation with
`is_error`, an aider or SWE-agent error string, a cline tool error. An exception is a `crash`
only if it leaves that channel. Where the host agent has a catch-all around tool calls, the
harness also sends the same request through the host's own tool-execution step. It records
what the model would then see as `agent_step`, next to the cell, without changing the class.
The tool broke its contract either way, but the reader should know whether the agent survives
it.

An error shown only to the human at the terminal is not the tool's channel. aider, for example,
prints some failures with `io.tool_error` but leaves `reflected_message` empty, so the model is
never told and carries on as if the edit landed. Such a cell counts as reported success; its
message starts `not sent to the model; terminal only:` so the reader can see why.

`documented-normalisation` is narrow on purpose. A tool's manifest entry may name a transform
(today only `eol-lf`: every CRLF becomes LF) together with a quote from that tool's own
documentation and where the quote lives. The class applies only when the observed bytes equal
the expected bytes after that exact transform and the mode, link and listing are intact. Any
other difference, or the same difference without a quote, is `silent-corruption`.

`differences` names what changed (CRLF count, BOM removed, final newline added, mode, symlink
replaced, tabs lost, NUL count, 0xE9 re-encoded, edit not applied, new files). It only
describes. It never decides a class.

## How tools are driven

Each tool lives in its own pinned environment under the git-ignored `work/tools/<env>/`. A
Python tool is installed from `tools/locks/<env>.txt` with `pip --require-hashes`, or, when it
is not published as a package, from its tagged release archive checked against a pinned sha256
(the commit SHA is recorded beside it). The Node and Rust environments are described below. `tools/MANIFEST.toml` names the package, version, release file hash and
entry point. A small driver per environment (`src/editfidelity/drivers/`) runs inside it,
loads only the tool and its language's standard library, reads a JSON list of requests (one per cell),
calls the tool's real applier entry point for each, and prints one JSON line: per request,
`reported` (`ok`, `error` or `exception`) and the message. One process serves every cell of a
tool, so the tool is imported once rather than once per hazard. The harness process holds no
tool code, so tools with conflicting dependencies can sit side by side. Drivers run with
`HOME` set to `work/home/`, so a tool that caches under the home directory (aider writes
`~/.aider/caches`) stays inside the work tree.

No driver may use the network. The runner puts `drivers/offline/` first on `PYTHONPATH`, so
every Python process a driver starts (including SWE-agent's tool subprocess) imports its
`sitecustomize.py`, and starts the Node driver with `node --import drivers/offline/offline.mjs`.
Both patch the socket layer: a lookup, reverse lookup, connection or datagram to anything but
loopback or a Unix socket writes `editfidelity: network use refused: …` to file descriptor 2 and
exits with code 3, and the runner turns that exit into a failed run, never a cell. A host counts
as loopback only if it is `localhost` or an address literal that is loopback (or unspecified, as
a bind uses); any other name, including one that merely starts with `127.` or `localhost`, is
refused before it reaches the resolver. In Python the guard covers `connect`, `connect_ex`,
`sendto`, `sendmsg`, `create_connection` and the five resolver calls (`getaddrinfo`,
`gethostbyname`, `gethostbyname_ex`, `gethostbyaddr`, `getnameinfo`) on both `socket` and
`_socket`; in Node, `net.Socket.prototype.connect`, every `lookup`, `lookupService`, `reverse`
and `resolve*` function on `dns`, `dns.promises` and both `Resolver` classes, and UDP `send` and
`connect`. Removing any one of these wrappers turns a test red; each test runs a refused call
under the guard exactly as the runner loads it. The guard is in-process: a native binary a tool
spawns, or a child that drops the inherited environment, is outside it. This matters in practice:
litellm, which the OpenHands and aider environments both import, downloads its model price list
from `raw.githubusercontent.com` at import unless `LITELLM_LOCAL_MODEL_COST_MAP=True`, which the
runner sets. With that variable removed, both drivers fail with `lookup of
'raw.githubusercontent.com'`. The goose driver is a Rust binary with no such hook; traced with
`strace -f -e trace=connect`, a full run makes no `connect()` call at all.

Where a tool is normally driven by a model's reply, the reply is scripted: aider's coder is
given the SEARCH/REPLACE or unified-diff text as its `partial_response_content` and runs its
own `apply_updates`. The model name is registered in aider's local model table, so aider does
not fetch its model database. When aider reports a failure only on the user's terminal
(`io.tool_error`) and sets no `reflected_message`, the cell records every such message in order,
marked as not sent to the model.

SWE-agent's `str_replace_editor` is an executable the agent runs as a shell command inside its
sandbox; the model sees the command's output. The driver runs the same script from the pinned
source with an argument vector (`str_replace <abs path> --old_str … --new_str …`), from the work
directory, with the tool's state file (`SWE_AGENT_ENV_FILE`) under `work/home/`. Its own error
channel is a message followed by `sys.exit` with a non-zero code: that is `error`. A Python
traceback on stderr is `exception`. The shell quoting SWE-agent wraps round the arguments is not
re-created, so a quoting defect in SWE-agent would not show here. Drivers run with
`LC_ALL=C.UTF-8`, which matters for SWE-agent: it first reads with the locale's encoding.

cline's file-edit tools come from its SDK, `@cline/core` on npm, the package the `cline` CLI
depends on. The environment is `npm ci --ignore-scripts` from a committed `package-lock.json`
that pins every package by integrity hash, run under a pinned Node major (22). The driver builds
each tool with the SDK's own `createDefaultTools` and default executors, with the work directory
as `cwd`, and calls the tool's `execute`, which is what cline's agent loop calls. Its returned
`{success: false, error}` is the tool's own error channel; a throw out of `execute` is
`exception` (the agent loop would catch it one level up). cline offers a model either `editor`
or `apply_patch`, never both, so each is built on its own. The VS Code extension's
`replace_in_file` edits through a VS Code text document and is not measured: its bytes on disk
depend on the editor host's own settings, not on cline's code alone.

goose's developer extension routes its `edit` tool to `EditTools::file_edit_with_cwd` in the
`goose` crate. `editfidelity install goose` unpacks the tagged source archive (sha256 checked),
adds the driver (`goose_edit.rs`) as an example of that crate and builds it with
`cargo build --locked --release`: every crate comes from the release's `Cargo.lock` and the
compiler from its `rust-toolchain.toml`. The driver calls the function once per request and
reports its `CallToolResult`: `is_error` is `error`, and a panic caught by `catch_unwind` would
be `exception`.

## The regression rule

`results/cells.json` holds every measured cell; `editfidelity run --write` refreshes it and
`editfidelity report` renders `results/matrix.md` from it. Each tool's entry in
`tools/MANIFEST.toml` lists the hazards it handles safely under `fixed`. A fixed cell that is
anything but `exact`, `clean-reject` or `documented-normalisation` fails both `editfidelity run`
(on what it just measured) and `editfidelity report --check` (on the committed cells, which needs
no tool installed). The rule covers `dirty-reject` and `crash` as well as `silent-corruption`.
`report --check` also fails when the matrix is stale, when a cell lacks its reproducer or
hashes, when a (tool, hazard) pair has no cell, when a safe cell is not listed under `fixed`,
or when a cell's class does not follow from its own data: `exact` needs the observed sha256 to
be the expected one, `clean-reject` needs it to be the input's, `documented-normalisation` needs
the manifest's transform applied to the expected bytes to give the observed sha256, and the
report (`ok`, `error`, `exception`) must fit the class. Input and expected sha256 must be the
corpus files'. So a class edited by hand in `cells.json` does not pass on the stored word alone;
and `run --check` fails when a fresh measurement differs from the committed cell. Moving to a new
release is: change the pin, `run --check` to see what moved, add newly safe hazards to `fixed`.

Each cell runs in a fresh directory at a fixed path under `work/runs/<tool>/<hazard>/`, and the
directory path is replaced with `<workdir>` in recorded messages. Every cell records the tool
version, the exact native edit input, the input, observed and expected sha256, and a one-line
reproducer. A cell without all of those is a lead, not a finding.

## What it cannot tell you

- **Only the applier path it drives.** An agent can wrap its applier in extra reading, linting
  or formatting before and after. A cell describes the named entry point, not every route to
  the disk.
- **Linux only.** File mode and symlink cells mean POSIX semantics. On Windows,
  `open(..., "w")` writes CRLF, so the same code can fail differently there.
- **Not the inode.** The snapshot is the bytes, mode, symlink and directory listing. Whether a
  tool rewrites the file in place or replaces it with a new inode is not recorded, so a broken
  hard link or lost extended attributes and ACLs do not show.
- **One edit shape.** A one-line replacement in the middle of a small file. Bugs that only
  appear with multi-hunk patches, edits at offset 0 or at EOF, or large files are out of reach
  until the corpus grows.
- **The edit text is a choice.** The edit is written from the decoded, BOM-free view a model
  would see. A tool that rejects that text (for example, because a BOM glued to line 1 breaks
  context matching) gets `clean-reject`, which is safe but is also friction. The message is
  kept so a reader can tell the two apart.
- **Behaviour is version-specific.** Every claim names the version it was measured on.

## Related work (searched 2026-09-27)

- **arXiv 2609.11957, "Look Before You Leap" (Robust-Apply)**: *location* misapplication of
  diff formats (fuzz, line ranges). Does not check the bytes outside the hunk.
- **Diff-XYZ (JetBrains Research, arXiv 2510.12487)**: whether *models* can apply, anti-apply
  and generate diffs.
- **Explicit Edit Benchmark (github.com/alexshpunt/explicit-edit-benchmark)**: 226
  deterministic edit tasks, graded byte for byte. It drives real models through agent CLIs
  with the user's own credentials, so it measures model plus harness together. It needs a key,
  varies with the model, and does not isolate the applier.
- **Single-project reports and fixes**: openclaw #124390 (`apply_patch` rewrites indentation,
  BOM, mixed CRLF, EOF newline), trae-agent #471 (`str_replace` rewrites every line ending),
  kimi-code #3946 (preserve BOM/line endings), strands-agents harness-sdk #4182 (tab
  expansion). These show the defect class is real and recurring. Each is one tool's own test,
  not a cross-tool, per-release oracle.

None of these runs the shipped appliers of several agents offline against a fixed byte-level
oracle and pins the result per release. That is the gap this fills.
