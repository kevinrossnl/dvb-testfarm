# SPDX-License-Identifier: GPL-2.0-or-later
"""One test at a time on a receiver, whoever starts it and from wherever."""

import re
import threading
import time

import pytest

from dvb_testfarm import lock as module
from dvb_testfarm.lock import Lock
from dvb_testfarm.outcome import NoResult, Reason
from dvb_testfarm.wait import wait_until

FILE = "media/hdd/dvb-testfarm.lock"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(module, "POLL", 0.1)


@pytest.fixture
def lock(ssh):
    """Make locks, as different computers would."""

    def make(owner, folder="/media/hdd", lease=600, **more):
        return Lock(ssh, owner, folder, lease, **more)

    return make


def later(monkeypatch, seconds):
    now = time.time
    monkeypatch.setattr(module, "now", lambda: now() + seconds)


def test_name_and_end_time_are_on_the_receiver(receiver, lock):
    lock("alice").acquire(0)

    text = (receiver.root / FILE).read_text()
    assert "owner=alice\n" in text
    begin, end = (int(re.search(rf"^{name}=(\d+)$", text, re.M)[1]) for name in ("begin", "end"))
    assert abs(begin - time.time()) < 20
    assert end - begin == 600


def test_the_second_waits_and_hears_by_whom_and_until_when(receiver, lock):
    lock("alice").acquire(0)
    before = (receiver.root / FILE).read_bytes()
    second = lock("bob")
    start = time.monotonic()

    with pytest.raises(NoResult) as caught:
        second.acquire(1)

    assert 1 <= time.monotonic() - start < 5
    assert caught.value.reason is Reason.BUSY
    until = time.strftime("%H:%M", time.gmtime(time.time() + 600))
    assert re.fullmatch(r"test-receiver is used by alice until \d\d:\d\d UTC", caught.value.detail)
    assert abs(int(caught.value.detail[-6:-4]) - int(until[3:])) in (0, 1, 59)
    second.release()  # also comes after `busy`
    assert (receiver.root / FILE).read_bytes() == before


def test_the_second_gets_it_when_the_first_is_done(lock):
    first, second = lock("alice"), lock("bob")
    first.acquire(0)
    threading.Timer(0.5, first.release).start()

    second.acquire(20)

    assert second.held


def test_only_one_of_many_gets_it(lock):
    locks = [lock(f"computer {number}") for number in range(8)]
    winners = []

    def attempt(one):
        try:
            one.acquire(0)
            winners.append(one)
        except NoResult:
            pass

    threads = [threading.Thread(target=attempt, args=(one,)) for one in locks]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(winners) == 1


def test_only_one_of_many_takes_over_an_expired_lock(receiver, lock):
    lock("gone").acquire(0)
    receiver.set_uptime(5601)

    test_only_one_of_many_gets_it(lock)


def test_release_removes_it(receiver, lock):
    before = receiver.everything()
    one = lock("alice")
    one.acquire(0)

    one.release()

    assert receiver.everything() == before
    assert not (receiver.root / "tmp/dvb-testfarm.mutex").exists()


def test_it_expires_by_itself(receiver, lock):
    lock("alice").acquire(0)
    receiver.set_uptime(5599)
    with pytest.raises(NoResult):
        lock("bob").acquire(0)
    receiver.set_uptime(5601)

    remark = lock("bob").acquire(0)

    assert "alice" in remark and "never finished" in remark


def test_it_survives_a_restart_and_a_clock_in_1970(receiver, lock, monkeypatch):
    lock("alice").acquire(0)
    receiver.restart()
    receiver.set_clock(60)

    with pytest.raises(NoResult, match="used by alice"):
        lock("bob").acquire(0)

    later(monkeypatch, 700)
    lock("bob").acquire(0)


def test_a_wrong_clock_of_the_second_computer_does_not_matter(lock, monkeypatch):
    lock("alice").acquire(0)
    later(monkeypatch, 100_000)

    with pytest.raises(NoResult, match="used by alice"):
        lock("bob").acquire(0)


def test_extending_keeps_the_begin_and_moves_the_end(receiver, lock):
    one = lock("alice")
    one.acquire(0)
    receiver.set_uptime(5500)
    one.extend()
    receiver.set_uptime(5900)

    with pytest.raises(NoResult, match="used by alice"):
        lock("bob").acquire(0)


def test_it_is_extended_during_a_long_test(receiver, lock):
    def end():
        text = (receiver.root / FILE).read_text()
        return int(re.search(r"^uptime_end=(\d+)$", text, re.M)[1])

    one = lock("alice", lease=0.6)  # on the receiver it is a whole second
    one.acquire(0)
    try:
        for uptime in range(5001, 5005):
            receiver.set_uptime(uptime)
            wait_until(lambda uptime=uptime: end() == uptime + 1, 10, "a longer lock")
    finally:
        one.release()


def test_release_leaves_the_lock_of_somebody_else(receiver, lock):
    first, second = lock("alice"), lock("bob")
    first.acquire(0)
    receiver.set_uptime(5601)
    second.acquire(0)

    with pytest.raises(RuntimeError, match="lost during the test.*bob"):
        first.release()

    assert "owner=bob\n" in (receiver.root / FILE).read_text()


def test_a_lock_that_disappeared_is_reported(receiver, lock):
    one = lock("alice")
    one.acquire(0)
    (receiver.root / FILE).unlink()

    with pytest.raises(RuntimeError, match="lost during the test"):
        one.release()


def test_own_lock_of_an_earlier_round_is_taken_over(lock):
    old, new = lock("alice"), lock("alice")
    old.acquire(0)
    old.keeper.stop()

    assert new.acquire(0, earlier=[old.id]) is None


def test_an_unreadable_lock_is_never_taken(receiver, lock):
    receiver.file(FILE, "something else")

    with pytest.raises(NoResult, match="cannot be read.*/media/hdd/dvb-testfarm.lock"):
        lock("bob").acquire(0)

    assert (receiver.root / FILE).read_text() == "something else"


def test_an_interrupted_change_is_reported(receiver, lock, monkeypatch):
    receiver.program("sleep", ":")
    (receiver.root / "tmp/dvb-testfarm.mutex").mkdir()

    with pytest.raises(NoResult, match="/tmp/dvb-testfarm.mutex"):
        lock("bob").acquire(0)


def test_a_change_that_is_stopped_leaves_nothing(receiver, lock, monkeypatch):
    """After Ctrl-C, or when a busy disk takes too long, the script is stopped halfway."""
    receiver.program("sync", "sleep 30")
    one = lock("alice")
    call = one.ssh.call
    monkeypatch.setattr(one.ssh, "call", lambda script, timeout: call(script, timeout=2))
    one.check_place = lambda: None
    before = receiver.everything()

    with pytest.raises(NoResult):
        one.acquire(0)

    assert not (receiver.root / "tmp/dvb-testfarm.mutex").exists()
    assert receiver.everything() == before
    receiver.program("sync", ":")
    lock("bob").acquire(0)


def test_a_name_cannot_add_lines(receiver, lock):
    lock("eve\nend=99999999999\x1b[0m" + "x" * 200).acquire(0)

    lines = (receiver.root / FILE).read_text().splitlines()
    assert len(lines) == 7
    with pytest.raises(NoResult) as caught:
        lock("bob").acquire(0)
    assert len(caught.value.detail) < 150


def test_release_after_the_connection_was_lost(receiver, lock):
    one = lock("alice")
    receiver.fault("lost", after=1)
    with pytest.raises(NoResult):
        one.acquire(0)
    receiver.repair("lost")
    assert (receiver.root / FILE).exists()  # it was placed, but we did not hear it

    one.release()

    assert not (receiver.root / FILE).exists()


def test_release_without_any_connection_is_silent(receiver, lock):
    one = lock("alice")
    receiver.fault("down")
    with pytest.raises(NoResult):
        one.acquire(0)

    one.release()


# Where it is


@pytest.mark.parametrize(
    ("folder", "why"),
    [
        ("/tmp", "does not survive a restart"),
        ("/media/net/films", "network"),
        ("/media/none", "does not exist"),
        ("/etc", "more than one image"),
    ],
)
def test_a_place_that_does_not_work_is_refused(receiver, lock, folder, why):
    with pytest.raises(NoResult, match=why) as caught:
        lock("alice", folder=folder).acquire(0)

    assert caught.value.reason is Reason.ERROR
    assert not caught.value.repeat
    assert not list(receiver.root.rglob("*.lock"))


def test_own_storage_is_fine_with_one_image(receiver, lock):
    lock("alice", folder="/etc", single_image=True).acquire(0)
    assert (receiver.root / "etc/dvb-testfarm.lock").exists()


def test_own_storage_is_fine_without_multiboot(receiver, lock):
    (receiver.root / "boot/STARTUP").unlink()
    receiver.file("proc/cmdline", "root=/dev/mtdblock1\n")

    lock("alice", folder="/etc").acquire(0)


def test_storage_that_is_not_mounted_is_the_storage_of_the_image(receiver, lock):
    receiver.file("proc/mounts", "/dev/root / ext4 rw 0 0\n")

    with pytest.raises(NoResult, match="more than one image"):
        lock("alice").acquire(0)
