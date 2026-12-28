# SPDX-License-Identifier: GPL-2.0-or-later
"""The rules for a finding, and the text for an issue."""

import pytest
import yaml

from dvb_testfarm.findings import finding as module
from dvb_testfarm.findings.finding import STATES, main, read

COMMIT = "1" * 40
GOOD = {
    "title": "Crash with the key 0",
    "project": "openatv",
    "commit": COMMIT,
    "state": "confirmed",
    "what": "enigma2 stops.",
    "steps": ["Open the menu.", "Press 0."],
    "expected": "Nothing happens.",
    "crash": "KeyError: 0",
    "seen": {"enigma2 on a pc": "2 of 2", "image in a container": "1 of 1"},
    "not_tested": "A receiver.",
    "cause": "It counts from 1.",
    "proposal": "Count from 0.",
    "diff": "-start = 1\n+start = 0\n",
    "severity": "crash in ordinary use",
    "searches": [{"query": "repo:x key 0", "found": "nothing"}],
}


@pytest.fixture(autouse=True)
def nobody(monkeypatch):
    """The words of this computer must not matter here."""
    monkeypatch.setattr(module, "private_words", lambda devices, path: ["Sandcastle"])


@pytest.fixture
def file(tmp_path):
    def write(name="one.yaml", **changes):
        data = {key: value for key, value in {**GOOD, **changes}.items() if value is not None}
        path = tmp_path / name
        path.write_text(yaml.safe_dump(data))
        return str(path)

    return write


def test_text(file, capsys):
    assert main([file()]) == 0

    out = capsys.readouterr()
    assert out.out.startswith("# Crash with the key 0\n")
    for part in ("1. Open the menu.\n2. Press 0.", COMMIT, "```\nKeyError: 0\n```", "Count from 0"):
        assert part in out.out
    assert "- enigma2 on a pc: 2 of 2 times" in out.out
    assert "```diff\n-start = 1\n+start = 0\n```" in out.out
    assert "ordinary use" not in out.out
    assert "repo:x" not in out.out  # for ourselves, not for them
    assert "1 confirmed" in out.err


@pytest.mark.parametrize(
    "changes, problem",
    [
        ({"steps": None}, "steps: is missing"),
        ({"severity": "bad"}, "severity: must be one of"),
        ({"not_tested": None}, "not_tested: is missing"),
        ({"project": "other"}, "project: must be one of"),
        ({"commit": "abc1234"}, "commit: must be a full hash"),
        ({"also": {"openpli": "abc"}}, "also.openpli: must be a full hash"),
        ({"also": {"other": COMMIT}}, "also.other: must be one of"),
        ({"seen": None}, "seen: say where"),
        ({"seen": {"pc": "often"}}, "seen.pc: write it as"),
        ({"seen": {"pc": "1 of 5", "image": "1 of 1"}}, "do it at least 2 times in one place"),
        ({"searches": None}, "searches: look first"),
        ({"searches": [{"query": "x"}]}, "searches[0]: must have"),
        ({"searches": ["x"]}, "searches[0]: must have"),
        ({"what": "At 192.168" + ".7.8 it stops."}, "an address in a network"),
        ({"crash": 'File "/home/somebody/x.py"'}, "a home folder"),
        ({"cause": "Ask me" + "@example.org"}, "an e-mail address"),
        ({"what": "In the sandcastle it stops."}, "a private word of 10 letters"),
    ],
)
def test_what_is_not_ready_is_not_printed(file, capsys, changes, problem):
    assert main([file(**changes)]) == 1

    out = capsys.readouterr()
    assert out.out == ""
    assert problem in out.err
    assert "andcastle" not in out.err.replace("in the sandcastle", "")


def test_private_words_from_a_file(file, tmp_path, capsys):
    (tmp_path / "words").write_text("MENU\n")

    assert main([file(), "--words", str(tmp_path / "words")]) == 1


def test_only_what_is_confirmed_is_printed(file, capsys):
    files = [file("a.yaml", state="candidate", seen=None), file("b.yaml", state="dropped")]

    assert main(files) == 0
    out = capsys.readouterr()
    assert out.out == ""
    assert "0 confirmed" not in out.err.split(";")[1]
    assert "1 candidate, 0 confirmed, 1 dropped" in out.err


def test_newest(file, capsys, monkeypatch):
    asked = []

    def newest(project):
        asked.append(project)
        return COMMIT if project == "openatv" else "2" * 40

    monkeypatch.setattr(module, "newest", newest)

    assert main([file(), file("b.yaml"), "--newest"]) == 0
    assert asked == ["openatv"]
    assert main([file(also={"openvix": COMMIT}), "--newest"]) == 1
    assert "openvix: the newest version is 222222222222 now" in capsys.readouterr().err


@pytest.mark.parametrize(
    "text, problem",
    [
        ("[]", "must be a mapping"),
        ("title: x", "is missing"),
        (yaml.safe_dump({**GOOD, "colour": "red"}), "unknown field colour"),
        (yaml.safe_dump({**GOOD, "state": "sure"}), "state must be one of"),
        ("a: [", "expected"),
    ],
)
def test_a_file_that_is_wrong(tmp_path, capsys, text, problem):
    path = tmp_path / "wrong.yaml"
    path.write_text(text)

    assert main([str(path)]) == 1
    assert problem in capsys.readouterr().err


def test_states_are_explained():
    from pathlib import Path

    docs = (Path(__file__).resolve().parents[2] / "docs/findings.md").read_text(encoding="utf-8")

    assert [state for state in STATES if f"`{state}`" not in docs] == []
    assert [name for name in GOOD if f"\n{name}:" not in docs] == []


def test_the_example_in_the_docs(tmp_path):
    import re
    from pathlib import Path

    docs = (Path(__file__).resolve().parents[2] / "docs/findings.md").read_text(encoding="utf-8")
    path = tmp_path / "example.yaml"
    path.write_text(re.search(r"```yaml\n(title.*?)```", docs, re.DOTALL)[1])

    assert read(path).problems() == []
