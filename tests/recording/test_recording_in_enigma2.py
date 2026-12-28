# SPDX-License-Identifier: GPL-2.0-or-later
"""The real thing: the clock, a timer and two devices, with enigma2 for the pc.

These tests need Docker. They are skipped without it, and on the machines of CI,
where enigma2 would be built again every time.
"""

import os
import shutil
import subprocess

import pytest


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")

NAME = os.environ.get("DVB_TESTFARM_NAME", "dvb-testfarm-pc")
PLACE = f"""
    kind: pc
    impact: reversible
    settings:
      name: {NAME}
      cpus: {min(6, os.cpu_count())}
"""
START = """
import time
from datetime import timedelta

import pytest

from dvb_testfarm.modules import tables
from dvb_testfarm.modules.stream import PretendTuner, Transponder, rate_of
from dvb_testfarm.services import media
from dvb_testfarm.wait import wait_until

pytest_plugins = ["dvb_testfarm.clock"]
pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")
SEARCH = pytest.mark.dut("pretend-tuner", "settable-clock")
CABLE = 306000

def search(tuner, data, rate):
    transponder = Transponder("dvb-c", CABLE, data, rate)
    tuner.on_air(transponder)
    ((_, reference),) = tuner.scan(transponder)
    return reference
"""


@pytest.fixture
def run(pytester):
    (pytester.path / "devices.yaml").write_text(f"devices:\n  one:{PLACE}  two:{PLACE}")

    def run(source):
        pytester.makepyfile(START + source)
        return pytester.runpytest_subprocess("--dut-impact=reversible")

    return run


def test_timer_of_tomorrow(run):
    """enigma2 records at the time of a timer, and nobody waits for that."""
    result = run(
        """
ADD = '''
from time import time
from RecordTimer import RecordTimerEntry
from ServiceReference import ServiceReference

begin = int(time()) + 24 * 60 * 60
timer = RecordTimerEntry(ServiceReference({reference!r}), begin, begin + 600, "Film", "", None)
timer.dirname = "/media/hdd/movie/"
session.nav.RecordTimer.record(timer)
session.dvb_testfarm_timer = timer
'''
STATE = "result = session.dvb_testfarm_timer.state"
LOOK = "session.nav.RecordTimer.calcNextActivation(); " + STATE  # it looks every 100 seconds
WAITING, PREPARED, RUNNING, ENDED = range(4)

@SEARCH
def test_it(dut, clock):
    data = media("test.ts").read_bytes()
    reference = search(PretendTuner(dut), data, rate_of(data))
    assert dut.run(["mkdir", "-p", "/media/hdd/movie"]).code == 0
    dut.python(ADD.format(reference=reference))
    assert dut.python(LOOK) == WAITING

    clock.move(days=1, seconds=2)
    wait_until(lambda: dut.python(LOOK) == RUNNING, 40, "the recording")
    recorded = "cat /media/hdd/movie/*Film.ts | wc -c"
    wait_until(
        lambda: int(dut.run(["sh", "-c", recorded]).stdout) > 300_000, 40, "a part of the film"
    )

    clock.move(minutes=11)
    wait_until(lambda: dut.python(LOOK) == ENDED, 40, "the end")
"""
    )
    result.assert_outcomes(passed=1)


def test_what_enigma2_does_with_a_clock_that_is_wrong(run):
    """It takes the time of the stream when that differs less than two minutes."""
    result = run(
        """
def watch(dut, clock, number, ahead, says):
    "Play a channel that enigma2 does not know yet. Its time is ahead of the clock."
    services = [tables.Service(100 + number, "News")]
    data = tables.stream(
        tables.basic(number, 0x20FA, services, now=clock.now() + ahead), 10
    )
    transponder = Transponder("dvb-c", CABLE + number * 8000, data, tables.RATE)
    tuner = PretendTuner(dut)
    tuner.on_air(transponder)
    ((_, reference),) = tuner.scan(transponder)
    tuner.play(reference)
    wait_until(lambda: says in dut.read("/tmp/enigma2.log").decode(errors="replace"), 40, says)

@SEARCH
def test_it(dut, clock):
    dut.stop_enigma2()
    settings = dut.read("/etc/enigma2/settings") + b"config.crash.debugDVBTime=true\\n"
    dut.write("/etc/enigma2/settings", settings)
    dut.start_enigma2()

    # It always takes the first one. (Below 16 seconds it changes the clock with adjtime, and
    # by how much is a matter of chance: it does not fill in the microseconds.)
    watch(dut, clock, 1, timedelta(seconds=40), "set transponder difference")
    wait_until(lambda: clock.off() > 15, 30, "the first time")
    first = clock.off()
    assert first <= 41

    watch(dut, clock, 2, timedelta(hours=1), "No correction found, store")
    assert abs(clock.off() - first) <= 2

    watch(dut, clock, 3, timedelta(seconds=100), "Difference less than 120, use")
    wait_until(lambda: clock.off() > first + 40, 30, "the time of the stream")
"""
    )
    result.assert_outcomes(passed=1)


def test_clock_is_right_after_the_test(run):
    result = run(
        """
@pytest.mark.dut("settable-clock")
def test_it(dut, request):
    clock = request.getfixturevalue("clock")
    before = dut.python("from time import time; result = time()")
    clock.move(hours=-5)
    assert dut.python("from time import time; result = time()") < before - 4 * 3600
    assert abs(time.time() - before) < 60  # that of this computer
    clock.__exit__(None)
    assert abs(dut.python("from time import time; result = time()") - time.time()) < 5

def test_without(dut):
    assert dut.run(["date", "-s", "@1000000000"]).code == 1
"""
    )
    result.assert_outcomes(passed=2)


def test_two_devices(run):
    """Two enigma2s at once, each with its own files and its own state."""
    result = run(
        """
@pytest.mark.other_dut("enigma2.python")
def test_it(dut, other_dut):
    assert {dut.device.name, other_dut.device.name} == {"one", "two"}
    for each, name in ((dut, "mine"), (other_dut, "other")):
        each.python(f"session.dvb_testfarm_name = {name!r}")
        each.write("/tmp/name", name.encode())
    assert dut.python("result = session.dvb_testfarm_name") == "mine"
    assert other_dut.python("result = session.dvb_testfarm_name") == "other"
    assert (dut.read("/tmp/name"), other_dut.read("/tmp/name")) == (b"mine", b"other")
"""
    )
    result.assert_outcomes(passed=1)
