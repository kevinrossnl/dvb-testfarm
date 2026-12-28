# SPDX-License-Identifier: GPL-2.0-or-later
"""The clock of a receiver is put back: after the test, and also without the test."""

import subprocess
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from dvb_testfarm.clock import GUARD, NOTE, Clock, ClockRefused
from dvb_testfarm.config import Device
from dvb_testfarm.connect.ssh import Ssh
from dvb_testfarm.outcome import NoResult, Reason
from dvb_testfarm.places.receiver import ReceiverPlace
from dvb_testfarm.wait import wait_until

ADDRESS = "192.0.2.10"
UPTIME = 5000
PANEL = "proc/stb/fp/rtc"


@pytest.fixture
def receiver(receivers):
    """The fake receiver. Its clocks stand still until a test moves them."""
    receiver = receivers[ADDRESS]
    receiver.start = int((receiver.home / "date").read_text())
    return receiver


@pytest.fixture
def dut(receiver, tmp_path):
    # As in a real round, nobody else has this name: stopping a round looks at every program
    # of this computer, also at those of a test that runs at the same time.
    name = uuid.uuid4().hex

    def make(**fields):
        place = ReceiverPlace(Device("tv", "receiver", address=ADDRESS, **fields))
        keys = tmp_path / "keys"
        place._ssh = Ssh("tv", ADDRESS, keys / "login", keys / "known_hosts")
        place._ssh.round = name
        return place

    return make


def clock_of(receiver):
    return int((receiver.home / "date").read_text())


def pass_time(receiver, seconds):
    receiver.set_uptime(UPTIME + seconds)
    receiver.set_clock(clock_of(receiver) + seconds)


def test_set_and_put_back(receiver, dut):
    moment = datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC)
    with Clock(dut()) as clock:
        clock.set(moment)
        assert clock.now() == moment
        pass_time(receiver, 100)
        assert clock.now() == moment + timedelta(seconds=100)
        clock.move(hours=-1)
        assert clock.now() == moment + timedelta(seconds=100 - 3600)

    assert clock_of(receiver) == receiver.start + 100
    assert not (receiver.root / NOTE[1:]).exists()
    wait_until(lambda: not receiver.processes(), 10, "the end of the guard")


def test_put_back_after_a_failure(receiver, dut):
    with pytest.raises(AssertionError), Clock(dut()) as clock:
        clock.move(days=1)
        raise AssertionError

    assert clock_of(receiver) == receiver.start


def test_nothing_happens_when_nobody_sets_it(receiver, dut):
    before = receiver.everything()
    with Clock(dut()) as clock:
        clock.now()

    assert receiver.everything() == before
    assert receiver.processes() == []


def test_the_receiver_puts_it_back_when_the_test_is_gone(receiver, dut):
    """Also when what the round left behind is stopped, as the next round does."""
    place = dut()
    clock = Clock(place, minutes=2).__enter__()
    clock.move(hours=1)
    lost, place.ssh.round = place.ssh.round, uuid.uuid4().hex
    place.ssh.stop_round(lost)
    assert clock_of(receiver) == receiver.start + 3600

    receiver.set_uptime(UPTIME + 121)

    wait_until(lambda: not (receiver.root / NOTE[1:]).exists(), 20, "the guard")
    assert clock_of(receiver) == receiver.start + 121


def test_a_test_that_takes_too_long(receiver, dut):
    with pytest.raises(NoResult, match="more than 2 minutes"), Clock(dut(), minutes=2) as clock:
        clock.move(hours=1)
        receiver.set_uptime(UPTIME + 121)
        wait_until(lambda: not (receiver.root / NOTE[1:]).exists(), 20, "the guard")

    assert clock_of(receiver) == receiver.start + 121


def test_next_test_puts_back_what_was_left(receiver, dut):
    Clock(dut()).__enter__().move(hours=1)

    with Clock(dut()) as clock:
        assert clock.now().timestamp() == receiver.start


def test_when_something_else_keeps_it_wrong(receiver, dut):
    with pytest.raises(NoResult, match="off by 500 s") as caught, Clock(dut()) as clock:
        clock.move(hours=1)
        wrong = receiver.start + 500
        receiver.program("date", f'if [ "$1" = -s ]; then :; else echo {wrong}; fi')

    assert caught.value.reason is Reason.NOT_RESTORED


@pytest.mark.parametrize(("off", "written"), [(3600, True), (5, False)])
def test_clock_of_the_front_panel(receiver, dut, off, written):
    """enigma2 may have written the wrong time to it, and takes it from there later."""
    panel = receiver.file(PANEL, "0\n")
    with Clock(dut()) as clock:
        clock.move(hours=1)
        panel.write_text(f"{receiver.start + off}\n")

    assert int(panel.read_text()) == receiver.start + (0 if written else off)


def test_refused_with_timers(receiver, dut):
    receiver.timer(time.time() + 86400, time.time() + 90000)

    with pytest.raises(ClockRefused, match="there are timers"), Clock(dut()) as clock:
        clock.move(hours=1)

    assert clock_of(receiver) == receiver.start


def test_forbidden(receiver, dut):
    with pytest.raises(Exception, match="forbids clock"), Clock(dut(forbidden=("clock",))) as clock:
        clock.move(hours=1)

    assert clock_of(receiver) == receiver.start


def test_a_moment_needs_a_time_zone(dut):
    with pytest.raises(ValueError, match="time zone"), Clock(dut()) as clock:
        clock.set(datetime(2030, 1, 1))


def test_a_device_that_does_not_allow_it(receiver, dut):
    receiver.program("date", 'if [ "$1" = -s ]; then echo not permitted >&2; exit 1; fi; echo 9')

    with pytest.raises(NoResult, match="cannot be set: not permitted"), Clock(dut()) as clock:
        clock.move(hours=1)

    assert not (receiver.root / NOTE[1:]).exists()


def test_the_guard_ends_when_there_is_nothing_to_guard(tmp_path):
    """The clock was refused, and the note was gone before the guard read it."""
    never = "999999999999"
    subprocess.run(["sh", "-c", GUARD, "guard", tmp_path / "gone", never], timeout=10, check=True)


# The library for the pc

ASK = """
import datetime, os, subprocess, time
start = time.monotonic()
time.clock_settime(time.CLOCK_REALTIME, 2_000_000_000)
print(int(time.time()) - 2_000_000_000, datetime.datetime.now(datetime.UTC).year)
print(int(subprocess.check_output(["date", "+%s"])) - 2_000_000_000)
subprocess.run(["date", "-s", "@1000000000"], check=True, stdout=subprocess.DEVNULL)
print(int(time.time()) - 1_000_000_000)
print(time.monotonic() - start < 30)
"""


def test_library(library, tmp_path):
    """All programs see the same clock, and that of this computer does not change."""
    state = tmp_path / "state"
    state.write_bytes(bytes(8))
    before = time.time() - time.monotonic()

    done = library("settable-clock/clock.c", state)(ASK)

    assert done.stderr == ""
    first, year, second, third, monotonic = done.stdout.split()
    assert all(0 <= int(each) <= 20 for each in (first, second, third))
    assert (year, monotonic) == ("2033", "True")
    assert abs(time.time() - time.monotonic() - before) < 5


def test_library_without_a_change(library, tmp_path):
    state = tmp_path / "state"
    state.write_bytes(bytes(8))
    now = time.time()

    done = library("settable-clock/clock.c", state)("import time; print(time.time())")

    assert 0 <= float(done.stdout) - now < 20


ADJUST = """
import ctypes, struct, time
libc = ctypes.CDLL(None, use_errno=True)
for seconds, microseconds in ((-1, 0), (0, 9 * 10**12), (100, 0)):
    before = time.time()
    code = libc.adjtime(struct.pack("qq", seconds, microseconds), None)
    print(code, round(time.time() - before))
"""


def test_library_refuses_to_adjust_too_much(library, tmp_path):
    """As the C library does; enigma2 sometimes asks for years."""
    state = tmp_path / "state"
    state.write_bytes(bytes(8))

    done = library("settable-clock/clock.c", state)(ADJUST)

    assert done.stdout.splitlines() == ["0 -1", "-1 0", "0 100"], done.stderr
