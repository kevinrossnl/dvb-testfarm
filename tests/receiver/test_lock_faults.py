# SPDX-License-Identifier: GPL-2.0-or-later
"""What the lock does when something stops halfway, on the receiver or on this computer."""

import subprocess

import pytest

from dvb_testfarm import lock as module
from dvb_testfarm.lock import Lock
from dvb_testfarm.outcome import NoResult, Reason

FILE = "media/hdd/dvb-testfarm.lock"
MUTEX = "tmp/dvb-testfarm.mutex"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(module, "POLL", 0.1)


@pytest.fixture
def lock(ssh):
    def make(owner, **more):
        return Lock(ssh, owner, "/media/hdd", 600, **more)

    return make


@pytest.mark.parametrize("how", [subprocess.TimeoutExpired("ssh", 1), KeyboardInterrupt()])
def test_a_change_that_is_stopped_halfway_does_not_block_the_receiver(
    receiver, lock, ssh, monkeypatch, how
):
    """After Ctrl-C the script on the receiver is stopped, but never with the mutex in place."""
    begun = receiver.home / "begun"
    receiver.program("sync", f'[ -e "{begun}" ] || {{ touch "{begun}"; sleep 20; }}')
    one, run = lock("alice"), subprocess.run

    def stop_during_sync(command, **more):
        if b"lock.new" not in more.get("input", b"") or begun.exists():
            return run(command, **more)
        process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        process.stdin.write(more["input"])
        process.stdin.close()
        while not begun.exists():
            assert process.poll() is None
        process.kill()
        process.wait()
        raise how

    monkeypatch.setattr(subprocess, "run", stop_during_sync)
    with pytest.raises((NoResult, KeyboardInterrupt)):
        one.acquire(0)

    assert not (receiver.root / MUTEX).exists()
    one.release()
    lock("bob").acquire(0)


def test_confirm(receiver, lock):
    first, second = lock("alice"), lock("bob")
    first.acquire(0)
    first.confirm()  # nothing to say
    (receiver.root / FILE).unlink()
    first.confirm()  # an image that does not mount the disk looks the same
    second.acquire(0)

    with pytest.raises(NoResult, match="lost during the test: now held by bob") as caught:
        first.confirm()
    assert caught.value.reason is Reason.BUSY
    assert not caught.value.repeat
    assert "owner=bob\n" in (receiver.root / FILE).read_text()


def test_confirm_also_extends(receiver, lock):
    one = lock("alice")
    one.acquire(0)
    receiver.set_uptime(5500)
    one.confirm()

    assert "uptime_end=6100\n" in (receiver.root / FILE).read_text()


def test_a_disk_that_became_full(receiver, lock):
    """What is there stays whole, and is still ours at the end."""
    one = lock("alice")
    one.acquire(0)
    before = (receiver.root / FILE).read_text()
    (receiver.root / f"{FILE}.new").symlink_to("/dev/full")
    one.extend()

    assert (receiver.root / FILE).read_text() == before
    one.release()
    assert not (receiver.root / FILE).exists()


def test_a_full_disk_gives_no_lock(receiver, lock):
    (receiver.root / f"{FILE}.new").symlink_to("/dev/full")

    with pytest.raises(NoResult, match="cannot be written"):
        lock("alice").acquire(0)
    assert not (receiver.root / FILE).exists()


def test_a_disk_that_became_read_only(receiver, lock):
    one = lock("alice")
    one.acquire(0)
    receiver.program("rm", "exit 1")

    with pytest.raises(RuntimeError, match="the lock cannot be removed"):
        one.release()


def test_a_restart_before_the_lock_was_extended(receiver, lock, monkeypatch):
    """Only then the clock of the other computer counts. After extending it does not."""
    one = lock("alice")
    one.acquire(0)
    receiver.restart()
    one.extend()
    now = module.now
    monkeypatch.setattr(module, "now", lambda: now() + 100_000)

    with pytest.raises(NoResult, match="used by alice"):
        lock("bob").acquire(0)


@pytest.mark.parametrize("line", ["end=soon", "uptime_end=", "end=1;reboot"])
def test_a_damaged_lock_is_never_taken(receiver, lock, line):
    one = lock("alice")
    one.acquire(0)
    one.keeper.stop()
    path, name = receiver.root / FILE, line.partition("=")[0]
    lines = [text for text in path.read_text().splitlines() if not text.startswith(f"{name}=")]
    path.write_text("\n".join([*lines, line, ""]))
    receiver.set_uptime(99_999)

    with pytest.raises(NoResult, match="cannot be read"):
        lock("bob").acquire(0)


@pytest.mark.parametrize("late, taken", [(630, False), (700, True)])
def test_after_a_restart_the_clocks_may_differ_a_minute(receiver, lock, monkeypatch, late, taken):
    one = lock("alice")
    one.acquire(0)
    one.keeper.stop()
    receiver.restart()
    now = module.now
    monkeypatch.setattr(module, "now", lambda: now() + late)

    if taken:
        lock("bob").acquire(0)
    else:
        with pytest.raises(NoResult, match="used by alice"):
            lock("bob").acquire(0)


def test_what_is_mounted_last_counts(receiver, lock):
    """Network storage on top of a disk hides that disk."""
    receiver.add("proc/mounts", "server:/films /media/hdd nfs rw 0 0\n")

    with pytest.raises(NoResult, match="network storage"):
        lock("alice").acquire(0)
