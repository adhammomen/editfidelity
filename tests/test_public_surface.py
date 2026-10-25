"""What the shipped tree says: the README's matrix, its figures, and its vocabulary.

The README carries a copy of the matrix so a reader sees it on the first screen. A copy is the
first thing to rot, so it is held to the rendered `results/matrix.md` table here, and the test
count and clone URL it states are held to the suite and to `pyproject.toml`.

The vocabulary check keeps build-process and working-file terms out of every shipped file. The
terms are stored as sha256 digests, never as words, so this file is scanned like every other
and carries none of them itself.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"

MATRIX_BLOCK_RE = re.compile(r"<!-- BEGIN matrix -->\n(.*?)<!-- END matrix -->", re.S)
TABLE_RE = re.compile(r"^## Matrix\n\n(.*?)\n\n", re.S | re.M)


def _readme() -> str:
    return README.read_text(encoding="utf-8")


def test_readme_matrix_is_the_rendered_matrix() -> None:
    block = MATRIX_BLOCK_RE.search(_readme())
    assert block, "README.md has no <!-- BEGIN matrix --> block"
    table = TABLE_RE.search((ROOT / "results" / "matrix.md").read_text(encoding="utf-8"))
    assert table, "results/matrix.md has no matrix table"
    assert block.group(1).strip() == table.group(1).strip()


def test_readme_matrix_is_on_the_first_screen() -> None:
    lines = _readme().splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith("| hazard |"))
    assert first < 25, f"the matrix starts on line {first + 1}"


def test_readme_is_at_most_200_lines() -> None:
    assert _readme().count("\n") <= 200


def test_readme_states_the_collected_test_count() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--co", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    collected = re.search(r"(\d+) tests? collected", result.stdout)
    assert collected, result.stdout[-300:]
    stated = re.search(r"The test suite \((\d+) tests\)", _readme())
    assert stated, "README.md no longer states how many tests the suite has"
    assert stated.group(1) == collected.group(1)


def test_readme_states_the_fixed_and_cell_counts() -> None:
    manifest = tomllib.loads((ROOT / "tools" / "MANIFEST.toml").read_text(encoding="utf-8"))
    fixed = sum(len(spec.get("fixed", [])) for spec in manifest["tool"].values())
    cells = json.loads((ROOT / "results" / "cells.json").read_text(encoding="utf-8"))
    stated = re.search(r"\((\d+) of (\d+)\)", _readme())
    assert stated, "README.md no longer states how many cells are fixed"
    assert (int(stated.group(1)), int(stated.group(2))) == (fixed, len(cells))


#: Until the push, the clone URL carries this placeholder and the README's status section says so;
#: after it, a real URL and no placeholder anywhere. Never a mix.
PLACEHOLDER = "adhammomen"
PLACEHOLDER_URL = f"https://github.com/{PLACEHOLDER}/editfidelity"
PUBLISHED_URL_RE = re.compile(r"https://github\.com/[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/editfidelity")
PLACEHOLDER_NOTE = "is a placeholder; it is filled"
#: Shapes a left-over template token takes. This file defines them and is not scanned for them.
PLACEHOLDER_TOKEN_RE = re.compile(
    r"<(?:account|owner|user(?:name)?|org(?:ani[sz]ation)?|repo(?:sitory)?|your[\w-]*)>"
    r"|\byour[-_](?:account|user(?:name)?|org)\b|\bOWNER/REPO\b",
    re.I,
)


def _placeholder_lines(placeholder_url: bool) -> frozenset[str]:
    """The only lines that may carry the placeholder: the clone command, the package URL, the
    status note. None once the URL is filled in."""
    if not placeholder_url:
        return frozenset()
    return frozenset({f"git clone {PLACEHOLDER_URL}", f'Repository = "{PLACEHOLDER_URL}"'})


def test_repository_url_has_one_source_of_truth() -> None:
    readme = _readme()
    cloned = re.search(r"^git clone (\S+)", readme, re.M)
    assert cloned, "the README quickstart no longer clones anything"
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["license"] == "MIT"
    url = cloned.group(1)
    assert url == project["urls"]["Repository"], (
        f"README clones {url} but pyproject.toml says {project['urls']['Repository']}"
    )
    placeholder_url = url == PLACEHOLDER_URL
    assert placeholder_url or PUBLISHED_URL_RE.fullmatch(url), f"not this repository: {url}"

    notes = [line for line in readme.splitlines() if PLACEHOLDER_NOTE in line]
    if placeholder_url:
        assert len(notes) == 1 and PLACEHOLDER in notes[0], "the placeholder URL is not explained"
    else:
        assert not notes, "the URL is filled in but the README still calls it a placeholder"

    allowed = _placeholder_lines(placeholder_url)
    stray = [
        f"{path.relative_to(ROOT)}:{lineno}: {match.group(0)}"
        for path in _shipped_files()
        if path != Path(__file__).resolve()
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        )
        for match in PLACEHOLDER_TOKEN_RE.finditer(line)
        if not (
            match.group(0) == PLACEHOLDER
            and (line.strip() in allowed or (placeholder_url and PLACEHOLDER_NOTE in line))
        )
    ]
    assert not stray, f"placeholder tokens left in shipped files: {stray}"


def test_readme_names_every_measured_tool_version() -> None:
    readme = _readme()
    for release in (
        "openhands-tools 1.49.6",
        "aider-chat 0.86.2",
        "SWE-agent 1.1.0",
        "@cline/core 0.0.86",
        "goose 1.52.0",
    ):
        assert release in readme, release


def test_aider_decode_cells_state_how_they_are_reached() -> None:
    """aider drops a file it cannot decode from the chat before the prompt is built, so its two
    decode cells are reachable only for a file the model was never shown. The footnote, the
    aider bullet and the cells' note must all say so, and the bullet must give the final-newline
    finding its context."""
    readme = _readme()
    footnote = readme.split("<!-- END matrix -->", 1)[1].split("\n## ", 1)[0]
    assert "`aider-editblock`" in footnote and "`utf16le-bom`" in footnote, footnote
    assert "the error goes to the terminal, not to the model" in footnote, footnote

    bullet = next(p for p in readme.split("\n- ") if p.startswith("**aider**"))
    for phrase in ("never shown", "aider/coders/base_coder.py:604", "convention"):
        assert phrase in bullet, phrase

    manifest = tomllib.loads((ROOT / "tools" / "MANIFEST.toml").read_text(encoding="utf-8"))
    notes = manifest["tool"]["aider-editblock"].get("notes", [])
    note = next((n for n in notes if "`utf16le-bom`" in n and "`latin1`" in n), "")
    assert "never shown" in note and "base_coder.py:604" in note, notes
    assert f"- `aider-editblock`: {note}" in (ROOT / "results" / "matrix.md").read_text(
        encoding="utf-8"
    )


def test_every_relative_link_resolves() -> None:
    text = re.sub(r"^```.*?^```\n", "", _readme(), flags=re.S | re.M)
    broken = [
        target
        for target in re.findall(r"\[[^\]]*\]\(([^)\s#]+)[^)]*\)", text)
        if not target.startswith(("http://", "https://")) and not (ROOT / target).exists()
    ]
    assert not broken, broken


# --- vocabulary --------------------------------------------------------------------------------

#: Tracked working files the published tree does not contain, by the digest of their lowercased
#: file name.
NOT_SHIPPED = frozenset(
    {
        "22c2a3755137d3855db905740872b5b57673166f657825f7b3b97046867d51e0",
        "12680dc716b00eb0b8bfebcc6c0395eb6b06194c1566489d626dcd0b9a229a0c",
        "cbb5787865ca58a358b7bd4bcc729b95e18610df36adf4516ddf0a6b4657e474",
    }
)
#: Digests of the token runs no shipped file may contain. A line is lowercased and cut at every
#: punctuation mark other than a hyphen or a full stop; each piece is tokenised into words, digit
#: runs (each written `#`), hyphens and full stops; every run of one to four consecutive tokens,
#: joined by single spaces, is hashed and looked up here.
BANNED = frozenset(
    {
        "013d426819a5cd93d518009f3053258614768e890d62662beab80f5602879d38",
        "09cf980b5ff304ac11b7f6d2c5c263da2a867425798ef5cc5d2ebcf55c4fcd23",
        "e12ce8285efc67c6d93d3a122e2589ed95089bcbb775ba5634d94e2b8385db07",
        "c9ad8f2cc1294afa0ef22fc2c019ff7243cdd272b2147ddca3f34c5036b05768",
        "98deda7aef4c558d355524af8578dca22e94db32c3dae471a4288cda81e36cb8",
        "18eeeac4d02767a1289804924b7adfa356d5026e1880394296cf9750baa6415a",
        "e09fa66ef1f73cdeafaa683e431502eb3c87d4f3f26f0106968c7f27f6fe4fb1",
        "59458508a0827cff5f80ed091ebd8808fbe67c97357b58ca00a278e7359dec20",
        "9719e847cc13504b9e0417184f713db1580c23d05ffce326107cc6f6b6783b27",
        "8f383ccddc6f17eb57a96c711523e4a8072d8e791b4a773ea0153e0d993d03e1",
        "94a168d2da574b00ec6c787377278465271cf2b97e68af076fc3eee87eba8664",
        "302b9802cf466d65a43ec5cc75f39b31acc9ca37feefefcc3088d7faf57751cd",
        "6caf478de5dc7edd3f52963a47802c95a71fa387bab113d517b7f6c42ce9937d",
        "fc4c93522e3e4c5a69e93fdba15872aa81cdfd7519b4704ff489fd6b15724175",
        "ab573e8139691e9cd11b24bc78f1d689c3d703129d0f21f278291dfae3b00f22",
        "9372f407a17a70657a3e8d80254e5ce700f470559f85aa038d110a79609dc7d6",
        "d7c03a4f00ea1373b3a7fc78f18904f98d9b9bc3a5796b676e7d48b8ae385cf3",
        "afbe2109460dfab3b3b77429a75f76e44ae2204c1147e005339157ddc8a7774d",
        "0eac387649ed731c6fa3b9f92bee8919a01f0845013f7edd5c8f8ffb717bada5",
        "30f70ea187c4d53001caf1fd2431b9cbf6852daf454b46c89eee9884569afe7c",
        "029885843950156ecc6c9d50e766800eec8670412c411b04414bf86bdeb95abf",
        "39af1188d0b37515a486ec33e3ed6bea835782fd67ef890207dcc09b14834de1",
        "f771c95127690d40a773992a4fe69ac08b40f4d60a48bd80d6934e0c6eccbcef",
        "c032d87b14925f326903c890af27ecce48a1a8a8d1a5cede07ec2eeb7f020676",
        "fc54f391f2bc5df6ef78041070ee9d59747e3a9ea6d4bab9fbdf0d7004aeee8e",
        "da0e513b86418b1c956fd0f290ace36bed56407836b4f008c1e6e764ed9338bc",
        "6a83f9222c780a1d2078c3827941447c6e31cf12d68dfdb62c1b847d496d885a",
    }
)
TOKEN_RE = re.compile(r"[a-z]+|\d+|[-.]")
BREAK_RE = re.compile(r"[^\w\s.-]")
LONGEST_RUN = 4


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _shipped_files() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True
    ).stdout.decode("utf-8", "surrogateescape")
    paths = [ROOT / rel for rel in out.split("\0") if rel]
    return sorted(
        path for path in paths if path.is_file() and _digest(path.name.lower()) not in NOT_SHIPPED
    )


def _banned_runs(line: str, banned: frozenset[str] = BANNED) -> set[str]:
    found = set()
    for piece in BREAK_RE.split(line.lower()):
        tokens = ["#" if token.isdigit() else token for token in TOKEN_RE.findall(piece)]
        for n in range(1, LONGEST_RUN + 1):
            for i in range(len(tokens) - n + 1):
                if (key := _digest(" ".join(tokens[i : i + n]))) in banned:
                    found.add(key)
    return found


def test_the_tokeniser_finds_multi_token_runs() -> None:
    step, dotted = _digest("step #"), _digest("notes . md")
    assert _banned_runs("Step 7 wrote NOTES.md.", frozenset({step, dotted})) == {step, dotted}
    assert _banned_runs("steps: 7", frozenset({step})) == set()


def test_no_shipped_file_carries_a_banned_term() -> None:
    """Every tracked file except the working files the published tree drops is scanned, this one
    included."""
    files = _shipped_files()
    assert Path(__file__).resolve() in files
    assert len(files) >= 30, f"only {len(files)} shipped files found; the scan is vacuous"
    offenders = [
        f"{path.relative_to(ROOT)}:{lineno}"
        for path in files
        for lineno, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        )
        if _banned_runs(line)
    ]
    assert not offenders, f"shipped lines carrying a banned term: {offenders}"
