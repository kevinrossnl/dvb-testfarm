# SPDX-License-Identifier: GPL-2.0-or-later
"""A disk that does not answer any more during a recording.

    python -m dvb_testfarm.replay 3d4e5eb38e replays/t15_recording_write_error.py \
        --dut-config replays/devices.yaml --dut-impact=reversible

openATV enigma2, commit 3d4e5eb38e. When writing fails, enigma2 stops the recording. It
then saved a list with the moments at which a programme began. For that it looked in the
index of the recording (`.sc`), as memory. When the disk did not give that page either,
the kernel stopped enigma2.

There is no disk here. A small library in front of the C library lets writing fail, and
the page is one that the kernel really cannot give (docs/recording.md). So this shows
what enigma2 does with such a disk. It does not show that a usb disk that is pulled out
of a receiver behaves like this.
"""

from datetime import UTC, datetime

import pytest

from dvb_testfarm.modules import tables
from dvb_testfarm.modules.stream import PretendTuner, Transponder, rate_of
from dvb_testfarm.modules.usbswitch import PretendUsbSwitch
from dvb_testfarm.replay import control
from dvb_testfarm.services import media
from dvb_testfarm.wait import wait_until

pytest_plugins = ["dvb_testfarm.modules.usbswitch"]
pytestmark = pytest.mark.dut(
    "enigma2.python", "pretend-tuner", "unreliable-storage", impact="reversible"
)

FOLDER = "/media/hdd/movie"
SMALL = "/dev/shm"  # storage in memory with a limit; every container has it
PAGE = 4096  # enigma2 writes the index per page
START = datetime(2026, 1, 2, 20, 15, tzinfo=UTC)

RECORD = """
from enigma import eServiceReference, iRecordableService

names = {{getattr(iRecordableService, name): name for name in dir(iRecordableService)
         if name.startswith("ev")}}
session.dvb_testfarm_events = []

def happened(service, event):
    session.dvb_testfarm_events.append(names.get(event, event))

session.nav.record_event.append(happened)
recording = session.nav.recordService(eServiceReference({reference!r}))
result = [recording.prepare({path!r}, 0, 0, 0, "name", "", ""), recording.start()]
session.dvb_testfarm_recording = recording
"""
STOP = """
session.nav.stopRecordService(session.dvb_testfarm_recording)
del session.dvb_testfarm_recording
"""


def with_events(data):
    """Put two programmes in a stream, the second halfway, in place of empty packets."""
    count = len(data) // tables.PACKET
    halves = []
    for number, title in enumerate(("First", "Second")):
        event = tables.Event(number + 1, START, 30, title)
        service = tables.Service(1001, "Test service", events=[event])
        sections = tables.eit(1, 0xFF01, service, version=number)[:2]  # now and next
        halves.append([part for each in sections for part in tables.packets(tables.EIT, each)])
    waiting = {count * part // 8: halves[part // 4] for part in range(8)}
    result, queue, counter = bytearray(data), [], 0
    for number in range(count):
        queue += waiting.get(number, [])
        at = number * tables.PACKET
        if queue and result[at + 1 : at + 3] == b"\x1f\xff":
            packet = bytearray(queue.pop(0))
            packet[3] |= counter
            counter = counter + 1 & 15
            result[at : at + tables.PACKET] = packet
    assert not queue
    return bytes(result)


@pytest.fixture
def usb_switch(dut):
    return PretendUsbSwitch(dut, "/media/hdd")


@pytest.fixture
def record(dut):
    """Give a function that starts a recording and waits until both programmes began."""
    data = media("test.ts").read_bytes()
    transponder = Transponder("dvb-c", 306000, with_events(data), rate_of(data))
    tuner = PretendTuner(dut)
    tuner.on_air(transponder)
    ((_, reference),) = tuner.scan(transponder)

    def start(path):
        assert dut.run(["mkdir", "-p", path.rpartition("/")[0]]).code == 0
        assert dut.python(RECORD.format(reference=reference, path=path)) == [0, 0]
        wait_until(
            lambda: size(dut, f"{path}.sc") >= PAGE and happened(dut).count("evNewEventInfo") > 1,
            60,
            "a recording with two programmes",
        )

    return start


def size(dut, path):
    found = dut.run(["stat", "-c", "%s", path])
    return int(found.stdout) if found.code == 0 else 0


def happened(dut):
    return dut.python("result = session.dvb_testfarm_events")


def wait_for_write_error(dut):
    wait_until(lambda: "evRecordWriteError" in happened(dut), 60, "the report of enigma2")


def test_disk_that_does_not_answer(dut, record, usb):
    record(f"{FOLDER}/first.ts")

    usb.off(while_writing=True)

    wait_for_write_error(dut)  # enigma2 is still there to say so
    dut.python(STOP)
    usb.on()
    record(f"{FOLDER}/second.ts")  # and it still works
    assert "evRecordWriteError" not in happened(dut)


@control
def test_disk_that_is_full(dut, record):
    """The storage is really full here. The index can still be read then."""
    record(f"{SMALL}/first.ts")

    dut.run(["sh", "-c", f"cat /dev/zero >{SMALL}/rest"])

    wait_for_write_error(dut)
    dut.python(STOP)


@control
def test_ordinary_recording(dut, record):
    record(f"{FOLDER}/first.ts")

    dut.python("session.dvb_testfarm_recording.stop()\n" + STOP)

    # Two moments, each with a time of 8 bytes and a kind of 4.
    assert size(dut, f"{FOLDER}/first.ts.cuts") >= 2 * 12
    assert "evRecordWriteError" not in happened(dut)
