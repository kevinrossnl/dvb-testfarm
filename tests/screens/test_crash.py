# SPDX-License-Identifier: GPL-2.0-or-later
"""What a crash log says, and which test gets the crash."""

import re

import pytest

from dvb_testfarm.crash import parse

from .fake_enigma2 import CRASH_LOG


def test_a_crash_in_python():
    crash = parse(CRASH_LOG, "/logs/1.log")

    assert crash.error == "AttributeError: 'Menu' object has no attribute 'nothing'"
    assert crash.where == "Screens/Menu.py:571 in keyNumberGlobal"
    assert crash.details.splitlines()[0] == "Traceback (most recent call last):"
    assert crash.details.splitlines()[-1] == crash.error
    assert "dmesg" not in str(crash) and "ePyObject" not in str(crash)
    assert "crash log: /logs/1.log" in str(crash)


@pytest.mark.parametrize("stamp", ["17:49:55.4357 ", "<168390.692357> 16:37:32.0580 "])
def test_another_time_before_every_line(stamp):
    text = re.sub(r"^<.*?> ", stamp, CRASH_LOG, flags=re.MULTILINE)
    assert stamp in text

    assert parse(text) == parse(CRASH_LOG)


def test_the_last_traceback_counts():
    caught = CRASH_LOG.replace("AttributeError", "KeyError").replace("571", "12")

    assert parse(caught + CRASH_LOG).where == "Screens/Menu.py:571 in keyNumberGlobal"


@pytest.mark.parametrize("error", ["KeyError: 'menu'", "skin.SkinError: no", "AssertionError"])
def test_other_errors(error):
    text = f'Traceback (most recent call last):\n  File "<test>", line 2, in boom\n{error}\n'

    crash = parse(text)
    assert (crash.error, crash.where) == (error, "<test>:2 in boom")


def test_an_error_inside_python_names_the_line_of_enigma2():
    text = CRASH_LOG.replace(
        "<   10.204>",
        '<   10.203>   File "<frozen posixpath>", line 178, in dirname\n<   10.204>',
    )

    assert parse(text).where == "Screens/Menu.py:571 in keyNumberGlobal"


def test_a_signal_is_no_error_in_python():
    text = CRASH_LOG + (
        "<   11.0> Backtrace:\n<   11.1> /usr/bin/enigma2(n/a) [0x1234]\n"
        "<   11.2> /lib/libc.so.6(n/a) [0x5678]\n<   11.3> -------FATAL SIGNAL\n"
    )

    crash = parse(text)
    assert crash.error.startswith("a fatal signal")
    assert crash.details.startswith("Backtrace:") and "[0x5678]" in crash.details
    assert "AttributeError" not in str(crash)


@pytest.mark.parametrize("text", ["", "all is well\n", "Traceback (most recent call last):\n"])
def test_no_crash(text):
    assert parse(text) is None


def test_the_crash_belongs_to_the_test_in_which_it_happened(project):
    result = project.run(
        """
def test_before(screens): screens.current().press("down")
def test_notices(screens): screens.current().press("5")
def test_does_not_notice(dut): dut.session.crash()
def test_fails_because_of_it(dut):
    dut.session.crash()
    assert False, "the menu did not open"
def test_expects_it(screens):
    with pytest.raises(Enigma2Crash, match="keyNumberGlobal"):
        screens.current().press("5")
def test_after(dut): pass
""",
        "-rA",
    )

    result.assert_outcomes(passed=3, failed=3)
    for name in ("before", "expects_it", "after"):
        result.stdout.fnmatch_lines([f"PASSED *::test_{name}"])
    for name in ("notices", "does_not_notice", "fails_because_of_it"):
        result.stdout.fnmatch_lines([f"FAILED *::test_{name} - *Enigma2Crash: *AttributeError*"])
    result.stdout.fnmatch_lines(["*the menu did not open*"])


def test_a_picture_only_of_a_test_that_fails(project):
    result = project.run(
        """
@pytest.mark.parametrize("fails", [False, True])
def test_it(screens, fails):
    screens.current()
    if fails:
        pytest.fail("no")

def test_count(dut): assert dut.pictures == 1
"""
    )

    result.assert_outcomes(passed=2, failed=1)


def test_a_test_with_no_result_stays_that(project):
    result = project.run(
        """
from dvb_testfarm.outcome import NoResult, Reason
def test_it(screens):
    raise NoResult(Reason.CONNECTION, "the device is gone")
"""
    )

    result.stdout.fnmatch_lines(["*no result*", "*test_it: connection: the device is gone*"])
