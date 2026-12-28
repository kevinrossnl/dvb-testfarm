# SPDX-License-Identifier: GPL-2.0-or-later
"""Clear the log of a timer and save it.

    python -m dvb_testfarm.replay 96151a5c01 replays/t04_clear_timer_log.py \
        --dut-config replays/devices.yaml --dut-impact=reversible

openATV enigma2, commit 96151a5c01. After the log was saved, the list of timers did
as if the timer itself had been edited. It then asked for something that only an
edited timer has, and enigma2 crashed.

OpenPLi and OpenViX have an older screen for the log: closing it saves the log.
"""

import pytest

from dvb_testfarm.replay import control

COVERS = ["lib/python/Screens/Timer*.py", "lib/python/RecordTimer.py", "lib/python/timer.py"]
pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")

SKIN = "/usr/share/enigma2/MetrixHD"

# A timer far in the future. Without a tuner there are no channels, but a timer only
# needs the name of one. Its log has one line.
ADD_TIMER = """
from time import time
from RecordTimer import RecordTimerEntry
from ServiceReference import ServiceReference

begin = int(time()) + 30 * 24 * 60 * 60
service = ServiceReference("1:0:1:1:1:1:0:0:0:0:")
timer = RecordTimerEntry(service, begin, begin + 3600, "example", "", None)
timer.log(0, "a line in the log")
session.nav.RecordTimer.record(timer)
"""
COUNT = "result = len(session.nav.RecordTimer.timer_list)"
LOG = "result = [entry[2] for entry in session.nav.RecordTimer.timer_list[0].log_entries]"


def variant(dut):
    return dut.properties()["enigma2.variant"]


@pytest.fixture
def log(screens, files, dut):
    """The screen with the log of the only timer."""
    # At this resolution the skin lacks the icons of the list of timers.
    if variant(dut) != "openpli":  # that has another skin
        for name in ("wait", "rec", "prep", "done", "rep", "zap", "failed", "off"):
            icon = f"icons/timer_{name}.png"
            files.put(f"{SKIN}/{icon}", dut.read(f"{SKIN}/FHD/{icon}"))
    dut.python(ADD_TIMER)
    timers = screens.open("timers")
    assert dut.python(COUNT) == 1
    return timers.press("info", opens="timer log")


def test_clear_and_save(log, screens, dut):
    assert "a line in the log" in dut.python(LOG)

    log.press("blue", "green" if variant(dut) == "openatv" else "exit")

    assert screens.wait_for("timers").is_open() and dut.python(COUNT) == 1
    assert dut.python(LOG) == []


@control
def test_leave_without_saving(log, screens, dut):
    if variant(dut) == "openatv":
        log.press("blue")
    log.press("exit")

    assert screens.wait_for("timers").is_open() and dut.python(COUNT) == 1
    assert "a line in the log" in dut.python(LOG)
