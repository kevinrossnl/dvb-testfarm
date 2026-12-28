# SPDX-License-Identifier: GPL-2.0-or-later
"""The fixtures `screens` and `files`, and the look for a crash after every test."""

import contextlib

import pytest

from ..crash import Enigma2Crash, Watch
from ..needs import Impact
from ..outcome import NoResult
from ..report import evidence
from .control import Screens
from .files import Files

WATCH = pytest.StashKey[Watch]()


@pytest.fixture
def _dut_watch(request, dut):
    if WATCH not in request.node.stash:  # the hook below normally made it
        request.node.stash[WATCH] = Watch(dut)
    return request.node.stash[WATCH]


@pytest.fixture
def files(request, dut):
    """Files that a test prepares on the device. They are put back after it."""
    from ..plugin import needs_of  # that module loads this one

    def check_allowed():
        impact = needs_of(request.node).impact
        if dut.receiver and (impact is None or impact < Impact.REVERSIBLE):
            pytest.fail(
                'this test changes something on a receiver: say impact="reversible" in its mark',
                pytrace=False,
            )

    prepared = Files(dut, check_allowed)
    yield prepared
    prepared.put_back()


@pytest.fixture
def screens(dut, files, _dut_watch):
    """The screens of enigma2: open them, press keys, read them. See docs/screens.md."""
    shown = Screens(dut, _dut_watch, files)
    yield shown
    if not shown.restarted:
        return
    # enigma2 must not write its settings over the ones that we put back.
    dut.stop_enigma2()
    files.put_back()
    if dut.receiver:  # any other place is thrown away
        dut.start_enigma2()
        shown.wait_until_started()


# Crashes


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(fixturedef, request):
    """Start to look for crashes as soon as there is a device."""
    result = yield
    if fixturedef.argname == "dut" and hasattr(result, "crash_folders"):
        request.node.stash[WATCH] = Watch(result)
    return result


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    """Give a crash to the test in which it happened, and show how the screen was."""
    try:
        result = yield
    except NoResult:
        raise  # the device itself is the problem
    except (Exception, pytest.fail.Exception) as error:
        if watch := item.stash.get(WATCH, None):
            crash = error if isinstance(error, Enigma2Crash) else find_crash(watch)
            show(item, watch, crash)
            if crash is not None and crash is not error:
                raise crash from error
        raise
    if (watch := item.stash.get(WATCH, None)) and (crash := find_crash(watch)):
        show(item, watch, crash)
        raise crash
    return result


def find_crash(watch):
    """Return a crash that nobody told the test about, or None."""
    try:
        watch.look()
    except Enigma2Crash as crash:
        return crash
    except (Exception, NoResult) as error:  # what the test itself found counts more
        evidence.log("crash of enigma2", f"could not look for a crash: {error}")
    return None


def show(item, watch, crash):
    """Put evidence in the report. If that does not work, the test still counts."""
    with contextlib.suppress(Exception, NoResult):
        if crash:
            evidence.log("crash of enigma2", str(crash))
        if "screens" in item.funcargs:
            evidence.picture("the screen when the test failed", watch.place.picture())
