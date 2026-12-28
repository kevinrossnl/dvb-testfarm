# SPDX-License-Identifier: GPL-2.0-or-later
"""The statement, the steps for a failure, and measurements."""

import pytest

from dvb_testfarm.report.cases import Case, Round
from dvb_testfarm.report.texts import MOST_STEPS, failure, last_steps, measured, statement

RECEIVER = {
    "kind": "receiver",
    "system": "enigma2",
    "receiver": True,
    "model": "Example 4K",
    "image": "openATV 7.6",
    "version": "7.6+git1+abcdef1",
    "commit": "abcdef1",
    "drivers": "20260101",
}
PC = {"kind": "pc", "commit": "0123456789abcdef0123456789abcdef01234567"}


def say(*cases, **parts):
    return statement(Round(started="", tool="1.0", cases=list(cases), **parts))


def test_statement_names_everything():
    text = say(
        Case("test_a", "passed", **RECEIVER),
        Case("test_b", "failed", **RECEIVER),
        Case("test_a", "passed", **PC),
        Case("test_c", "skipped", reason="needs two tuners"),
        Case("test_d", "skipped", reason="needs two tuners"),
        Case("test_e", "no result", reason="busy", **RECEIVER),
        not_run=["test_f"],
    )

    assert text == (
        "Tested on:\n"
        "- Example 4K (receiver), image openATV 7.6, enigma2 7.6+git1+abcdef1, commit abcdef1,"
        " drivers 20260101: 1 passed, 1 failed\n"
        "  - failed: test_b\n"
        "- enigma2 on the pc, commit 0123456789ab: 1 passed\n"
        "\n"
        "Not tested on:\n"
        "- test_c, test_d (skipped: needs two tuners)\n"
        "- test_e (no result: busy)\n"
        "- test_f (the round was stopped)\n"
    )


def test_statement_is_honest_about_the_pc():
    text = say(Case("test_a", "passed", **PC))

    assert "- a receiver: none was used, so nothing is known about tuners" in text


def test_a_receiver_that_gave_no_result_was_not_tested():
    text = say(Case("test_a", "no result", reason="busy", **RECEIVER))

    assert "Tested on:\n- nothing\n" in text
    assert "- a receiver: none was used" in text


def test_what_a_receiver_does_not_tell_is_said():
    text = say(Case("test_a", "passed", kind="receiver", receiver=True))

    assert "- a receiver, image not known, version not known, drivers not known: 1 passed" in text


def test_the_version_is_that_of_the_system():
    """A receiver with another system than enigma2 must not be called enigma2."""
    text = say(Case("test_a", "passed", **{**RECEIVER, "system": "lantern", "version": "3.1"}))

    assert "image openATV 7.6, lantern 3.1, commit abcdef1" in text
    assert "enigma2" not in text


def test_a_version_of_nobody_knows_what():
    """A kind of place that names no system: say no more than is known."""
    text = say(Case("test_a", "passed", kind="shop", version="3.1"))

    assert "- shop, version 3.1: 1 passed" in text


def test_the_commit_of_a_plugin_is_named():
    text = say(Case("test_a", "passed", others={"openwebif.commit": "f" * 40}, **PC))

    assert "- enigma2 on the pc, commit 0123456789ab, openwebif commit ffffffffffff: 1" in text


def test_steps_for_a_failure():
    case = Case(
        "tests/test_menu.py::test_menu",
        "failed",
        messages=["KeyError: 'name'"],
        command="pytest tests/test_menu.py::test_menu --dut=desk",
        evidence=[{"is": "step", "text": "press MENU"}, {"is": "step", "text": "press 5"}],
        logs=[("enigma2", "start\n" * 300 + "```\nKeyError: 'name' error\n")],
        counts="failed in 3 of 45 rounds",
        **RECEIVER,
    )

    text = failure(case, "1.0")

    assert text.startswith("## Failed: tests/test_menu.py::test_menu\n\n- Tested on: Example 4K")
    assert "1. press MENU\n2. press 5\n" in text
    assert "```\npytest tests/test_menu.py::test_menu --dut=desk\n```" in text
    assert "failed in 3 of 45 rounds" in text
    assert "KeyError: 'name' error" in text
    assert text.count("start\n") == 0


def test_of_many_steps_only_the_last_are_there():
    """Pressing random keys for an hour gives thousands."""
    evidence = [{"is": "step", "text": f"key {number}"} for number in range(1, 4001)]
    text = failure(Case("test_a", "failed", evidence=evidence), "1.0")

    first = 4000 - MOST_STEPS + 1
    assert f"({first - 1} earlier steps left out)\n\n{first}. key {first}\n" in text
    assert "4000. key 4000\n" in text
    assert text.count("key ") == MOST_STEPS


def test_a_few_steps_are_all_there():
    assert last_steps(["a"] * MOST_STEPS) == (0, ["a"] * MOST_STEPS)
    assert last_steps([]) == (0, [])


@pytest.mark.parametrize(
    ("before", "after", "difference", "spread", "note"),
    [
        ([0.5, 0.48, 0.55], [0.1, 0.12], "\u22120.39 s (\u221278%)", "0.48 to 0.55", "do not"),
        ([1, 3], [2, 4], "+1 s (+50%)", "1 to 3", "overlap, so this can be chance"),
        ([0], [2], "+2 s", "measured once", "Measured once"),
        ([10000], [12345.6], "+2346 s (+23%)", "measured once", "Measured once"),
    ],
)
def test_measurement(before, after, difference, spread, note):
    found = measured({"name": "zap", "unit": "s", "before": before, "after": after})

    assert found["difference"] == difference
    assert found["before spread"].startswith(spread)
    assert note in found["note"]


def test_a_change_that_is_not_published_stays_visible():
    text = say(Case("test_a", "passed", kind="pc", commit="0123456789ab" * 3 + "0123+fedcba987654"))

    assert "commit 0123456789ab+fedcba987654: 1 passed" in text
