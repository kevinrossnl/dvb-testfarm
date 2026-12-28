# SPDX-License-Identifier: GPL-2.0-or-later
"""The matrix: what was tested where, when, and whether that is long ago."""

import json
import re
import shutil
from pathlib import Path

import pytest

from dvb_testfarm.report import history
from dvb_testfarm.report.cases import Case
from dvb_testfarm.report.matrix import main

from .test_public import ADDRESS, HOST, MAIL, WORD, privacy_check, private_word

DOCS = Path(__file__).resolve().parents[2] / "docs/testing-matrix.md"
DEFINITION = """
old_after: 30
functions:
  - {name: Menu, tests: ["*::test_menu*"]}
  - {name: Search, tests: ["*::test_search", "*::test_scan"], without: ["old/*"]}
images:
  - {name: openATV 7.6, image: "openATV 7.6*"}
  - {name: No image, image: ""}
hardware:
  - {name: Example 4K, kind: "*receiver", model: Example 4K}
  - {name: Container, kind: image}
  - {name: The pc, kind: pc}
"""
RECEIVER = {"kind": "receiver", "model": "Example 4K", "image": "openATV 7.6 20260101"}


class Matrix:
    def __init__(self, folder):
        self.folder = folder
        self.rounds = 0
        self.out = folder / "testing-matrix.json"
        self.define(DEFINITION)

    def define(self, text):
        (self.folder / "matrix.yaml").write_text(text)

    def round(self, day, *results, file="history", **place):
        """Add a round; a result is (test, outcome) or (test, outcome, other place)."""
        self.rounds += 1
        cases = [
            Case(test=f"tests/test_a.py::{test}", outcome=outcome, **(other or [place])[0])
            for test, outcome, *other in results
        ]
        history.add(self.folder / file, f"round {self.rounds}", f"{day} 10:00 UTC", cases)

    def make(self, *options, files=("history",), day="2026-03-01"):
        return main(
            [
                *(str(self.folder / file) for file in files),
                f"--define={self.folder / 'matrix.yaml'}",
                f"--out={self.out}",
                f"--day={day}",
                *options,
            ]
        )

    @property
    def data(self):
        return json.loads(self.out.read_text())

    @property
    def cells(self):
        return {
            (cell["function"], cell["image"], cell["hardware"]): (cell["outcome"], cell["date"])
            for cell in self.data["cells"]
        }

    @property
    def page(self):
        return self.out.with_suffix(".md").read_text()


@pytest.fixture
def matrix(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return Matrix(tmp_path)


SOLO = ("Menu", "openATV 7.6", "Example 4K")


def test_a_round_becomes_cells(matrix):
    container = {"kind": "image", "image": "openATV 7.6"}
    matrix.round(
        "2026-02-20",
        ("test_menu", "passed", RECEIVER),
        ("test_search", "failed", RECEIVER),
        ("test_menu", "passed", container),
        ("test_menu", "passed", {"kind": "pc"}),
    )

    assert matrix.make() == 0

    assert matrix.cells == {
        SOLO: ("passed", "2026-02-20"),
        ("Menu", "openATV 7.6", "Container"): ("passed", "2026-02-20"),
        ("Menu", "No image", "The pc"): ("passed", "2026-02-20"),
        ("Search", "openATV 7.6", "Example 4K"): ("failed", "2026-02-20"),
    }


def test_the_last_round_of_a_test_counts(matrix):
    matrix.round("2026-02-20", ("test_menu", "passed"), **RECEIVER)
    matrix.round("2026-02-10", ("test_menu", "failed"), **RECEIVER)  # added later, but older

    matrix.make()

    assert matrix.cells == {SOLO: ("passed", "2026-02-20")}


def test_one_failure_makes_the_cell_failed(matrix):
    """Also when only the other test of the function ran again, or on a second device."""
    matrix.round("2026-02-10", ("test_menu", "passed"), ("test_menu_keys", "failed"), **RECEIVER)
    matrix.round("2026-02-20", ("test_menu", "passed"), **RECEIVER)
    matrix.make()
    assert matrix.cells == {SOLO: ("failed", "2026-02-10")}

    matrix.round(
        "2026-02-21", ("test_menu_keys", "failed"), ("test_menu_keys", "passed"), **RECEIVER
    )
    matrix.make()
    assert matrix.cells == {SOLO: ("failed", "2026-02-21")}


def test_a_passed_cell_is_as_old_as_its_oldest_test(matrix):
    matrix.round("2026-01-10", ("test_menu", "passed"), ("test_menu_keys", "passed"), **RECEIVER)
    matrix.round("2026-02-20", ("test_menu", "passed"), **RECEIVER)

    matrix.make()

    assert matrix.cells == {SOLO: ("passed", "2026-01-10")}


def test_without_a_result_the_earlier_one_stays(matrix):
    matrix.round("2026-02-10", ("test_menu", "passed"), **RECEIVER)
    matrix.round("2026-02-20", ("test_menu", "no result"), **RECEIVER)
    matrix.round("2026-02-21", ("test_menu", "skipped"), ("test_scan", "skipped"), **RECEIVER)

    matrix.make()

    assert matrix.cells == {SOLO: ("passed", "2026-02-10")}


def test_a_pretended_model_is_no_hardware(matrix, capsys):
    matrix.round("2026-02-19", ("test_menu", "passed", {"kind": "pc"}))
    matrix.round("2026-02-20", ("test_menu", "passed"), **{**RECEIVER, "kind": "pc-imitation"})

    matrix.make()

    assert [key[2] for key in matrix.cells] == ["The pc"]
    assert "left out: hardware: pc-imitation Example 4K" in capsys.readouterr().out


def test_old_evidence_stands_out(matrix):
    matrix.round("2026-01-29", ("test_menu", "passed"), **RECEIVER)
    matrix.round("2026-01-30", ("test_scan", "passed"), **RECEIVER)

    matrix.make(day="2026-03-01")  # 31 and 30 days later

    assert {cell["function"]: cell["old"] for cell in matrix.data["cells"]} == {
        "Menu": True,
        "Search": False,
    }
    assert "| Menu | **OLD** passed 2026-01-29 |" in matrix.page
    assert "| Search | passed 2026-01-30 |" in matrix.page


def test_the_page_shows_what_was_not_tested(matrix):
    matrix.round("2026-02-20", ("test_menu", "failed"), **RECEIVER)

    matrix.make()

    assert "| Function | openATV 7.6, Example 4K |" in matrix.page
    assert "| Menu | **FAILED** 2026-02-20 |" in matrix.page
    assert "| Search | not tested |" in matrix.page
    assert matrix.data["functions"] == ["Menu", "Search"]


def test_the_same_from_a_copy_somewhere_else(matrix, tmp_path_factory):
    """Only the history and the definition count, not where they are or what was made before."""
    matrix.round("2026-01-10", ("test_menu", "passed"), **RECEIVER)
    matrix.round("2026-02-20", ("test_search", "failed"), file="second", **RECEIVER)
    matrix.make(files=("history", "second"))
    other = Matrix(tmp_path_factory.mktemp("other"))
    for name in ("history", "second"):
        shutil.copy(matrix.folder / name, other.folder / name)

    other.make(files=("second", "history"))

    assert other.out.read_bytes() == matrix.out.read_bytes()
    assert other.page == matrix.page
    assert len(other.cells) == 2


def test_an_earlier_day_can_be_made_again(matrix, capsys):
    matrix.round("2026-02-10", ("test_menu", "passed"), **RECEIVER)
    matrix.make(day="2026-02-15")
    before = matrix.out.read_bytes()
    matrix.round("2026-02-20", ("test_menu", "failed"), **RECEIVER)

    matrix.make(day="2026-02-15")

    assert matrix.out.read_bytes() == before
    assert "1 result is from after 2026-02-15" in capsys.readouterr().out


def test_a_test_that_is_gone_can_leave(matrix):
    history.add(
        matrix.folder / "history",
        "a",
        "2026-02-01 10:00 UTC",
        [Case(test="old/test_a.py::test_scan", outcome="failed", **RECEIVER)],
    )
    matrix.round("2026-02-20", ("test_scan", "passed"), **RECEIVER)

    matrix.make()

    assert matrix.cells == {("Search", "openATV 7.6", "Example 4K"): ("passed", "2026-02-20")}


def test_it_says_what_is_left_out(matrix, capsys):
    matrix.round(
        "2026-02-20",
        ("test_menu", "passed", RECEIVER),
        ("test_other", "passed", RECEIVER),
        ("test_menu", "passed", {**RECEIVER, "image": "OpenPLi 9"}),
    )
    with (matrix.folder / "history").open("a") as file:
        file.write('{"round": "cut\n')
        file.write('{"round": "x", "at": "soon", "test": "a", "outcome": "passed"}\n')

    matrix.make()

    said = capsys.readouterr().out
    assert "left out: test: tests/test_a.py::test_other" in said
    assert "left out: image: OpenPLi 9" in said
    assert "2 lines of the history could not be read" in said
    assert "OpenPLi" not in matrix.out.read_text() + matrix.page


def test_nothing_that_fits_keeps_the_earlier_matrix(matrix, capsys):
    matrix.round("2026-02-20", ("test_other", "passed"), **RECEIVER)
    matrix.out.write_text("earlier")

    assert matrix.make() == 2

    assert matrix.out.read_text() == "earlier"
    assert "no result fits" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("functions: [", "not valid YAML"),
        ("[]", "must be a mapping"),
        ("rooms: []", "rooms: unknown field"),
        (DEFINITION.replace("old_after: 30", ""), "old_after: is missing"),
        (DEFINITION.replace("30", "0"), "old_after: must be a number of days"),
        (DEFINITION.replace("30", "true"), "old_after: must be a number of days"),
        (DEFINITION.replace("name: Menu", "name: Search"), "functions[1].name: is there twice"),
        (DEFINITION.replace("name: Menu, ", ""), "functions[0].name: is missing"),
        (DEFINITION.replace('["*::test_menu*"]', "[]"), "functions[0].tests: must be a list"),
        (DEFINITION.replace('kind: "*receiver", ', ""), "hardware[0].kind: is missing"),
        (DEFINITION.replace("model: Example", "place: Example"), "hardware[0].place: unknown"),
        (DEFINITION.replace('image: ""', "image: 7"), "images[1].image: must be text"),
    ],
)
def test_a_mistake_in_the_definition(matrix, capsys, text, message):
    matrix.round("2026-02-20", ("test_menu", "passed"), **RECEIVER)
    matrix.define(text)

    assert matrix.make() == 2

    assert message in capsys.readouterr().err
    assert not matrix.out.exists()


# What becomes public

TEST = """
@pytest.mark.dut("kind=tv", impact="safe")
def test_menu_WORD(dut): pass
@pytest.mark.dut("kind=tv", impact="safe")
@pytest.mark.parametrize("name", ["ADDRESS"], ids=["ADDRESS"])
def test_menu_of(dut, name): raise OSError("WORD HOST ADDRESS MAIL")
"""


@pytest.fixture
def private_history(farm, monkeypatch):
    monkeypatch.chdir(farm.path)
    versions = {"image": f"openATV 7.6 {HOST}", "version": f"7.6 {MAIL}", "commit": WORD}
    farm.device(
        WORD,
        kind="tv",
        address=HOST,
        role="free",
        model=f"Example 4K {WORD} {ADDRESS}",
        script={"versions": versions},
    )
    test = TEST
    for name, value in (("WORD", WORD), ("HOST", HOST), ("ADDRESS", ADDRESS), ("MAIL", MAIL)):
        test = test.replace(name, value)
    farm.run(test, "--dut-history=out/history")
    farm.device(WORD, kind="tv", address=HOST, settings={"owner": "aunt jo"})
    definition = DEFINITION.replace("*receiver", "tv").replace("model: Example 4K", 'model: "Ex*"')
    (farm.path / "matrix.yaml").write_text(definition)
    return farm.path


def make_public(folder):
    return main(["out/history", "--define=matrix.yaml", f"--out={folder / 'out/matrix.json'}"])


def test_only_the_outcome_and_the_model_become_public(private_history):
    assert make_public(private_history) == 0

    data = json.loads((private_history / "out/matrix.json").read_text())
    (cell,) = data["cells"]
    assert cell.keys() == {"function", "image", "hardware", "outcome", "date", "old"}
    assert (cell["hardware"], cell["outcome"]) == ("Example 4K", "failed")
    words = private_history / "words.txt"
    words.write_text(private_word(WORD))
    for name in ("matrix.json", "matrix.md"):
        text = (private_history / "out" / name).read_text()
        for private in (
            WORD,
            HOST,
            "tv-hidden",
            ADDRESS,
            MAIL,
            "aunt",
            "test_",
            str(private_history),
        ):
            assert private not in text, private
        assert privacy_check(private_history, words, name).returncode == 0
    # The same check does find the private things in the results themselves.
    done = privacy_check(private_history, words, "history")
    for reason in ("a private word", "a network address", "an e-mail address"):
        assert reason in done.stdout


@pytest.mark.parametrize("private", [WORD, WORD.upper(), HOST, ADDRESS, MAIL, "aunt jo"])
@pytest.mark.parametrize("name", ["Menu", "openATV 7.6", "Example 4K"])
def test_a_private_name_in_the_definition_is_refused(private_history, capsys, name, private):
    path = private_history / "matrix.yaml"
    path.write_text(path.read_text().replace(f"name: {name}", f'name: "{name} {private}"'))

    assert make_public(private_history) == 2

    said = capsys.readouterr().err
    assert "[0].name: holds something private" in said
    assert private not in said
    assert not (private_history / "out/matrix.json").exists()


def test_without_devices_it_says_so(matrix, capsys):
    matrix.round("2026-02-20", ("test_menu", "passed"), **RECEIVER)

    matrix.make()

    assert "no devices.yaml" in capsys.readouterr().out


# The page about it


def test_the_example_in_the_docs_works(matrix):
    text = DOCS.read_text(encoding="utf-8")
    matrix.define(re.search(r"```yaml\n(.*?)```", text, re.DOTALL)[1])
    receiver = {"kind": "receiver", "model": "Vu+ Solo 4K", "image": "openATV 7.6"}
    matrix.round("2026-02-20", ("test_menu", "passed"), **receiver)

    assert matrix.make() == 0

    shown = json.loads(re.search(r"```json\n(.*?)```", text, re.DOTALL)[1])
    assert shown.keys() == matrix.data.keys()
    assert shown["cells"][0].keys() == matrix.data["cells"][0].keys()
    for option in ("--define", "--out", "--day", "--dut-config"):
        assert f"`{option}" in text
