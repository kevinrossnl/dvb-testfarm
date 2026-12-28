# SPDX-License-Identifier: GPL-2.0-or-later
"""A round starts only on a receiver that is fit for it, and that nobody needs."""

import time

import pytest

from dvb_testfarm.health import check
from dvb_testfarm.outcome import NoResult, Reason
from dvb_testfarm.systems.enigma2 import Enigma2

from .conftest import ENIGMA2


@pytest.fixture
def problems(ssh):
    return lambda **more: check(ssh, Enigma2(), **{"min_free_mb": 20, "quiet_minutes": 30, **more})


def test_healthy_and_nothing_is_written(receiver, problems):
    before = receiver.everything()

    assert problems() == []
    assert receiver.everything() == before


def test_enigma2_does_not_run(receiver, problems):
    receiver.file(f"proc/{ENIGMA2}/comm", "dropbear\n")

    assert problems() == ["enigma2 is not running"]


def test_enigma2_has_just_started(receiver, problems):
    receiver.set_uptime(50)

    assert problems() == ["enigma2 started only 30 s ago"]


def test_not_enough_room(receiver, problems):
    (receiver.home / "df").write_text("Filesystem x\n/dev/root 100000 90000 10240 90% /\n")

    assert problems() == ["only 10 MB free on the storage of the image, 20 MB needed"]


def test_read_only_storage(receiver, problems):
    receiver.file("proc/mounts", "rootfs / rootfs rw 0 0\n/dev/root / ext4 ro,relatime 0 0\n")

    assert problems() == ["the storage of the image is read-only"]


@pytest.mark.parametrize("offset", [-1_700_000_000, 600])
def test_wrong_clock(receiver, problems, offset):
    receiver.set_clock(time.time() + offset)

    (problem,) = problems()
    assert problem.startswith("the clock is wrong by ")


def test_software_is_being_installed(receiver, problems):
    receiver.file("proc/400/comm", "opkg\n")

    assert problems() == ["software is being installed (opkg)"]


@pytest.mark.parametrize("name", ["movie/A film.ts", "movie/A film.stream", "movie/A film.mp4"])
def test_recording_now(receiver, problems, name):
    receiver.record(name)

    with pytest.raises(NoResult) as caught:
        problems()

    assert caught.value.reason is Reason.BUSY
    assert caught.value.detail == "test-receiver: a recording is running"


@pytest.mark.parametrize("flags", ["02", "0102001", "0100002", "0102002"])
def test_a_recording_in_every_way_of_writing(receiver, problems, flags):
    receiver.record(flags=flags)

    with pytest.raises(NoResult, match="a recording is running"):
        problems()


def test_playing_a_recording_is_not_recording(receiver, problems):
    receiver.record(flags="0100000")

    assert problems() == []


def test_a_recording_goes_before_other_problems(receiver, problems):
    receiver.set_clock(0)
    receiver.record()

    with pytest.raises(NoResult, match="a recording is running"):
        problems()


@pytest.mark.parametrize(
    ("begin", "end", "more", "text"),
    [
        (-60, 600, {}, "a timer is active"),
        (1200, 3600, {}, "a timer starts at "),
        (1200, 1201, {"justplay": "1"}, "a timer starts at "),
        (1200, 3600, {"repeated": "127"}, "a timer starts at "),
    ],
)
def test_timer_now_or_soon(receiver, problems, begin, end, more, text):
    now = time.time()
    receiver.timer(now + begin, now + end, **more)

    with pytest.raises(NoResult, match=text) as caught:
        problems()

    assert "film" not in caught.value.detail


@pytest.mark.parametrize(
    ("begin", "end", "more"),
    [(3600, 7200, {}), (-7200, -3600, {}), (60, 600, {"disabled": "1"})],
    ids=["later", "over", "disabled"],
)
def test_other_timers_do_not_matter(receiver, problems, begin, end, more):
    now = time.time()
    receiver.timer(now + begin, now + end, **more)

    assert problems() == []


@pytest.mark.parametrize(
    ("line", "busy"),
    [
        ("0: 0A0200C0:1F41 0B0200C0:C350 01", True),
        ("0: 0A0200C0:1F41 0B0200C0:C350 06", False),
        ("0: 0A0200C0:0016 0B0200C0:C350 01", False),
        ("0: 0100007F:1F41 0100007F:C350 01", False),
    ],
    ids=["streaming", "closing", "ssh", "itself"],
)
def test_streaming_to_somebody_else(receiver, problems, line, busy):
    receiver.add("proc/net/tcp", f"   {line} 00000000:00000000 00:00000000\n")

    if busy:
        with pytest.raises(NoResult, match="streams to another device"):
            problems()
    else:
        assert problems() == []


def test_an_incomplete_answer_is_a_problem(receiver, problems):
    receiver.program("date", "false")

    assert problems() == ["the clock cannot be read"]
