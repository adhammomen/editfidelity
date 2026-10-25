# Review of editfidelity, read as a stranger

What a reader who has never seen this repository would check before trusting the matrix, what
was found, and what changed because of it. Line references are to the files as they are now.

## What was checked and holds

- **The committed matrix reproduces.** From a fresh `git clone`, with every tool installed
  from its pin, `editfidelity run --check` re-measured all 96 cells and matched
  `results/cells.json`. Two consecutive full runs wrote byte-identical JSON. The results do not
  depend on the checkout path: work-directory paths are rewritten to `<workdir>`.
- **The pins are the installed releases.** openhands-tools and openhands-sdk 1.49.6,
  aider-chat 0.86.2, SWE-agent 1.1.0 source, `@cline/core` 0.0.86, goose 1.52.0 built with
  `cargo --locked`.
- **The defect causes are real.** Six defect cells were re-run and their causes read in the
  installed upstream source: OpenHands `apply_patch` (text-mode read, `"w"` write, only
  `DiffError` caught), OpenHands `file_editor` symlink (`Path.replace` on the link path),
  SWE-agent tabs (`expandtabs()` over the whole file), cline Latin-1 (UTF-8 read and write,
  U+FFFD on the invalid byte), cline mixed EOL (`detectLineEnding` returns CRLF if any `\r\n`
  is present), aider final newline (`prep()` appends `\n`).
- **The classifier is conservative where it matters.** `exact` needs the expected bytes, the
  original mode, an intact link and an unchanged directory listing. A reject counts as clean
  only if all four are unchanged. The empty file has no exact result. No committed `exact` cell
  has an observed sha256 other than the expected one, and no `clean-reject` cell has one other
  than the input's.
- **`documented-normalisation` is narrow.** It needs a transform named in the tool's manifest
  entry, with a quote from that tool's own documentation, and the transform must actually change
  the expected bytes. Only aider's `--line-endings` (default: platform, so LF on Linux) qualifies.

## Findings and what was done

1. **"Offline" was true of the results but not of the process.** Importing litellm, which the
   OpenHands and aider environments both pull in, downloads a model price list from
   `raw.githubusercontent.com`. The cells did not depend on it: they were identical with every
   connection refused. But the README said the tools were driven offline, and an air-gapped run
   would have paid lookup timeouts.
   *Done:* the runner sets `LITELLM_LOCAL_MODEL_COST_MAP=True`, and every Python and Node driver
   process now runs behind a socket guard (`drivers/offline/`). Any lookup of, or connection
   to, anything but loopback ends the driver with exit code 3, and the run fails instead of
   recording a cell. With the variable removed, both drivers fail with
   `network use refused: lookup of 'raw.githubusercontent.com'`. The goose binary has no
   in-process guard. Traced with `strace -f -e trace=connect`, a full run of all eight tools
   made no `connect()` call.
2. **The README and the classifier docstring disagreed with the code about which classes are
   safe.** The code counts `documented-normalisation` as safe, and four fixed cells have that
   class. The README said only `exact` and `clean-reject` were safe. *Done:* both texts now name
   all three safe classes.
3. **`report --check` trusted the stored class.** CI has no tools installed, so a hand-edited
   `exact` on a cell whose own hashes say otherwise would have passed. *Done:*
   `report.inconsistent` recomputes what each class requires from the cell's own data: the
   observed, input and expected sha256, the recorded differences, and what the tool reported.
   For a documented cell it re-applies the manifest transform to the corpus bytes. It also
   checks the input and expected sha256 against the corpus. A test relabels the OpenHands
   symlink defect as `exact` and adds it to the fixed list. The fixed-cell rule alone passes
   that edit; `report --check` now fails it.
4. **The suite stayed green when the oracle's frame checks were broken.** Four mutations
   survived: `exact` ignoring the directory listing, a reject counted clean whenever the bytes
   match, and `snapshot` dropping either the listing or the link state. *Done:* new classifier
   tests cover the listing, mode and link on both the success and the reject path.
   `tests/test_runner.py` drives the real runner and classifier with a stub driver scripted to
   produce each class: it rewrites CRLF, replaces the link, leaves a stray file, changes the mode
   while reporting an error, and raises. Each of the four mutations now fails the suite.
5. **`run` without `--tool` failed outright if any one environment was missing,** after
   measuring the others and printing nothing. *Done:* tools that are not installed are named on
   stderr and skipped. The run fails only when nothing is installed.
6. **The two bold `crash` cells looked as bad as byte corruption.** The OpenHands agent's own
   step catches the escaping `UnicodeDecodeError` as a `ValueError` and hands the model an error,
   and the file is untouched. *Done:* the class stays `crash`, because the tool broke its own
   error contract, but the matrix cell now says `(agent step: error)` and the README says so
   under the matrix.
7. **aider's terminal-only message recorded the last error, not the cause.** The last message
   is the `NoneType … splitlines` from aider's own failure-report path. The decode error comes
   before it. *Done:* the cell records every terminal message in order.
8. **The cline note quoted text that is not in the shipped package.** *Done:* it now quotes the
   doc comment in `@cline/core` 0.0.86's `line-endings.d.ts` verbatim, and cites the pull
   request separately.
9. **The symlink cell said "edit not applied".** The edit had in fact been written, to a
   regular file that replaced the link. *Done:* it now reads "symlink replaced by a regular
   file; link target not edited".
10. **The quickstart said "Python 3.12 and nothing else",** but the tests call `git ls-files`.
    Measuring also needs Node 22 for cline and rustup for goose's toolchain. *Done:* the README
    names each of these.
11. **Hard links, inode replacement and extended attributes are not observed.** *Done:* listed
    under the limitations in the README and DESIGN.md. No cell is known to differ on them.

## Considered and left as is

- **A separate class for "reported success, changed nothing".** Two aider cells report success
  on files they could not decode and leave them untouched. They are `silent-corruption`, which
  the class definition covers ("or the edit was not made"), and their differences column says
  "edit not applied". A seventh class would widen the matrix for two cells. What the model is
  told is the defect either way.
- **Running the tools in CI.** That needs about 400 packages, Node 22 and a nine-minute cargo
  build. CI checks the committed cells for staleness, consistency and the fixed-cell rule. The
  re-measurement (`run --check`) is run from a clean clone instead.

## What this suite cannot tell you

It does not judge whether an edit was the right one. It covers only the entry point each driver
calls, on Linux, for one edit shape (a one-line replacement mid-file). It does not observe the
inode. Every result is specific to the release it names.
