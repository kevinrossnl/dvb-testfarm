# SPDX-License-Identifier: GPL-2.0-or-later
"""Which lines of a log matter, and what may be in the text of a report."""

from dvb_testfarm.report.cases import LAST_LINES, MOST_LINES, Case, Round, printable, relevant

CRASH = """\
Traceback (most recent call last):
  File "/usr/lib/enigma2/python/Screens/Menu.py", line 5, in ok

KeyError: 'name'"""


def test_an_exception_is_found_in_a_long_log():
    log = "\n".join(["start"] * 300 + [CRASH] + ["later"] * 300)

    assert relevant(log) == CRASH


def test_lines_from_different_places_are_apart():
    log = "\n".join(["error one", "fine", "fine", "Segmentation fault"])

    assert relevant(log) == "error one\n[...]\nSegmentation fault"


def test_without_an_error_the_end_is_shown():
    lines = [f"line {number}" for number in range(50)]

    assert relevant("\n".join(lines)).splitlines() == lines[-LAST_LINES:]
    assert relevant("") == ""


def test_many_errors_are_cut():
    shown = relevant("\n".join(f"error {number}" for number in range(100))).splitlines()

    assert shown[0] == "(60 earlier lines like these left out)"
    assert len(shown) == MOST_LINES + 1 and shown[-1] == "error 99"


def test_codes_for_a_terminal_are_removed():
    assert printable("\x1b[31mred\x1b[0m\0\ud800 a\r\nb\tc") == "red a\nb\tc"


def headline(*cases, **parts):
    round = Round(started="", tool="", cases=[Case(test="t", **case) for case in cases], **parts)
    return round.headline, round.good


def test_headline():
    passed, failed = {"outcome": "passed"}, {"outcome": "failed"}
    skipped, no_result = {"outcome": "skipped"}, {"outcome": "no result"}

    assert headline(passed, {**failed, "expected": "known"}) == ("No new failures", True)
    assert headline(passed, failed, failed) == ("2 new failures", False)
    assert headline(passed, no_result) == ("1 test without a result", False)
    assert headline(passed, not_run=["a", "b"]) == ("2 tests not run", False)
    assert headline(passed, errors=[("a.py", "")]) == ("1 file could not be read", False)
    assert headline(skipped) == ("Nothing was tested", False)
