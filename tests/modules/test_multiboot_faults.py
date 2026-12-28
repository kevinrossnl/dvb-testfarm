# SPDX-License-Identifier: GPL-2.0-or-later
"""Moments at which something goes wrong that a test in a test image must survive."""

import importlib.util
import json
from pathlib import Path

import pytest

from dvb_testfarm.connect.ssh import NoConnection
from dvb_testfarm.lock import Lock
from dvb_testfarm.modules import power
from dvb_testfarm.outcome import NoResult, Reason

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("multiboot_tests", HERE / "test_multiboot.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

visit, clean, cut_off = base.visit, base.clean, base.cut_off
SAFE, LOCK, ENIGMA2 = base.SAFE, base.LOCK, 321
impatient, quick_place, same_startup = base.impatient, base.quick_place, base.same_startup

pytestmark = pytest.mark.parametrize("receiver", ["sh"], indirect=True)


def enigma2(multi):
    return (multi.root / f"proc/{ENIGMA2}/comm").read_text().strip()


# The wrong image


@pytest.mark.usefixtures("same_startup")
@pytest.mark.parametrize("moment", ["_settle", "versions"])
def test_a_power_cut_between_the_start_and_the_test(multi, place, monkeypatch, moment):
    """The test image did start, but the test must not run in what came after it."""
    device = place()
    original = getattr(device, moment)

    def cut(*arguments):
        if multi.running == "1":
            multi.power_cut()
        return original(*arguments)

    monkeypatch.setattr(device, moment, cut)
    round = visit(device)
    with pytest.raises(NoResult, match="the receiver started again"):
        round.start()
    round.finish()

    assert clean(multi)


# Somebody else has the receiver now


def taken_by_bob(multi, device):
    """The computer of alice slept, the lock expired, and bob is busy now."""
    (multi.root / LOCK).unlink()
    Lock(device.ssh, "bob", "/media/hdd", 600).acquire(0)


def test_a_round_that_lost_its_lock_restarts_nothing(multi, place):
    device = place()
    round = visit(device)
    round.start()
    device.ssh.only = None
    taken_by_bob(multi, device)
    note, starts = multi.note.read_text(), multi.boot["starts"]

    with pytest.raises(NoResult, match="now held by bob") as caught:
        round.finish()

    assert caught.value.reason is Reason.NOT_RESTORED
    assert multi.boot["starts"] == starts
    assert multi.note.read_text() == note
    assert "owner=bob\n" in (multi.root / LOCK).read_text()


def test_a_round_that_lost_its_lock_leaves_the_power_on(multi, place):
    device = place()
    round = visit(device)
    round.start()
    plug = base.Plug(multi)
    device.ssh.only = None
    guard = power.Power(
        plug, device.ssh, device.before_power_off, lambda: power.check_device(device.device)
    )
    guard.cycle()
    assert plug.log == [False, True]
    taken_by_bob(multi, device)

    with pytest.raises(NoResult, match="now held by bob"):
        guard.cycle()
    assert plug.log == [False, True]


def test_the_lock_is_extended_right_after_a_restart(multi, place):
    """Until then the clock of another computer decides whether it has expired."""
    round = visit(place())
    round.start()
    boot = (multi.root / "proc/sys/kernel/random/boot_id").read_text()
    assert f"boot={boot}" in (multi.root / LOCK).read_text()
    round.finish()


# enigma2 in the default image


@pytest.mark.usefixtures("same_startup")
def test_ctrl_c_while_enigma2_stops_for_the_restart(multi, place, monkeypatch):
    device = place()

    def stop_and_interrupt(seen):
        device.ssh.ask("init 4")
        raise KeyboardInterrupt

    monkeypatch.setattr(device, "_restart", stop_and_interrupt)
    round = visit(device)
    with pytest.raises(KeyboardInterrupt):
        round.start()
    round.finish()

    assert clean(multi)
    assert enigma2(multi) == "enigma2"


@pytest.mark.usefixtures("same_startup", "impatient")
def test_a_restart_that_does_not_happen(multi, quick_place):
    multi.set(cannot_restart=["0"])
    # Our fake starts enigma2 before it asks whether a restart is possible.
    multi.receiver.program("reboot", ":")
    round = visit(quick_place())
    with pytest.raises(NoResult, match="did not restart"):
        round.start()
    round.finish()

    assert clean(multi)
    assert enigma2(multi) == "enigma2"


# An earlier round that was cut off


@pytest.mark.usefixtures("same_startup")
def test_a_recording_in_the_test_image_is_not_cut_off(multi, devices, place):
    """Nobody restarted it, and somebody uses it as it is."""
    cut_off(devices())
    multi.receiver.record()
    starts = multi.boot["starts"]
    round = visit(place(), SAFE)
    with pytest.raises(NoResult, match="slot 1.*a recording is running") as caught:
        round.start()
    assert caught.value.reason is Reason.BUSY
    round.finish()
    assert multi.boot["starts"] == starts and multi.running == "1"
    assert multi.note.exists()

    (multi.root / f"proc/{ENIGMA2}/fd/42").unlink()
    round = visit(place(), SAFE)
    round.start()
    round.finish()
    assert clean(multi)


# A receiver that is going down


@pytest.mark.usefixtures("same_startup")
def test_a_script_that_is_stopped_by_the_restart(multi, place, monkeypatch):
    device = place()
    look, broken = device._look, [RuntimeError("ended with code 143"), KeyError("cmdline")]

    def sometimes():
        if multi.boot["starts"] and broken:
            raise broken.pop()
        return look()

    monkeypatch.setattr(device, "_look", sometimes)
    round = visit(device)
    round.start()
    assert not broken
    round.finish()
    assert clean(multi)


@pytest.mark.usefixtures("same_startup")
@pytest.mark.parametrize("at", range(12))
@pytest.mark.parametrize("how", [KeyboardInterrupt, NoConnection])
def test_whatever_call_fails(multi, place, monkeypatch, at, how):
    """Stop at every call to the receiver in turn, from the first byte of the note on.

    One failure must never leave it in the test image, nor with a file that starts it.
    """
    device = place()
    ask, call, count = device.ssh.ask, device.ssh.call, [None]

    def fail():
        if count[0] is None:
            return
        count[0] += 1
        if count[0] == at + 1:
            raise how() if how is KeyboardInterrupt else NoConnection("lost", started=True)

    def failing_call(script, timeout=30):
        if "STARTUP_ONCE.new" in script:
            count[0] = 0
        answer = call(script, timeout)
        fail()  # it did happen, but nobody hears it
        return answer

    monkeypatch.setattr(device.ssh, "call", failing_call)
    assert ask  # `ask` goes through `call`
    round = visit(device)
    for step in (round.start, round.finish):
        try:
            step()
        except (KeyboardInterrupt, NoResult):
            pass

    assert clean(multi), json.dumps(multi.boot)
    assert enigma2(multi) == "enigma2"


def test_ctrl_c_while_the_lock_is_removed(multi, place, monkeypatch):
    """The next round of this computer knows its own lock, and does not wait for it."""
    device = place()
    round = visit(device, SAFE)
    round.start()
    device._lock.keeper.stop()
    monkeypatch.setattr(device._lock, "release", base.interrupt)
    with pytest.raises(KeyboardInterrupt):
        round.finish()
    assert (multi.root / LOCK).exists()

    round = visit(place(), SAFE)
    round.start()
    round.finish()
    assert clean(multi)


# Files that choose an image, and that are not what we think


def between(monkeypatch, device, action):
    """Do something after everything was checked, and just before anything is written."""
    monkeypatch.setattr(device, "_check_quiet", action)


def before_the_restart(multi, script):
    path = multi.home / "bin/reboot"
    path.write_text(
        path.read_text().replace("#!/bin/sh\n", f"#!/bin/sh\ncd {multi.root}/boot\n{script}\n")
    )


@pytest.mark.usefixtures("same_startup")
def test_another_image_starts_than_we_asked_for(multi, place):
    before_the_restart(multi, "[ ! -e STARTUP_ONCE ] || cat STARTUP_2 >STARTUP_ONCE")
    round = visit(place())
    with pytest.raises(NoResult, match="slot 1 did not start"):
        round.start()
    round.finish()

    assert multi.boot["slots_started"] == ["2", "0"]
    assert clean(multi)


def test_an_image_that_changes_startup_while_it_starts(multi, place):
    before_the_restart(multi, "cat STARTUP_2 >STARTUP")
    round = visit(place())
    with pytest.raises(NoResult, match="STARTUP is not what it was"):
        round.start()
    with pytest.raises(NoResult, match="STARTUP is not what it was"):
        round.finish()

    assert multi.boot["slots_started"] == ["1"]  # nobody knows where a restart would end


def test_somebody_chooses_another_default_just_before(multi, place, monkeypatch):
    device = place()
    other = (multi.root / "boot/STARTUP_2").read_text()
    between(monkeypatch, device, lambda: multi.receiver.file("boot/STARTUP", other))
    round = visit(device)
    with pytest.raises(NoResult, match="not as they should be"):
        round.start()
    with pytest.raises(NoResult, match="STARTUP is not what it was"):
        round.finish()

    assert multi.boot["starts"] == 0
    assert not multi.once.exists()  # or the next start would be our test image


@pytest.mark.parametrize("moment", ["before", "during"])
def test_the_start_of_somebody_else_stays(multi, place, monkeypatch, moment):
    device = place()
    other = (multi.root / "boot/STARTUP_2").read_text()
    round = visit(device)
    if moment == "before":
        between(monkeypatch, device, lambda: multi.once.write_text(other))
        with pytest.raises(NoResult, match="cannot be written"):
            round.start()
    else:
        round.start()
        multi.once.write_text(other)
    with pytest.raises(NoResult, match="STARTUP_ONCE that is not ours"):
        round.finish()

    assert multi.once.read_text() == other
    assert multi.running == ("0" if moment == "before" else "1")


@pytest.mark.usefixtures("same_startup")
def test_half_a_file_never_starts(multi, place):
    """As when the storage with STARTUP is full, and `cp` does not say so."""
    multi.receiver.program("cp", 'head -c 9 "$1" >"$2"')
    round = visit(place())
    with pytest.raises(NoResult, match="STARTUP_ONCE: it cannot be written"):
        round.start()
    round.finish()

    assert multi.boot["starts"] == 0
    assert clean(multi)


def test_a_folder_without_an_image(multi, place):
    (multi.root / "boot/linuxrootfs1/usr/lib/enigma.info").unlink()
    (multi.root / "boot/linuxrootfs1/etc/image-version").unlink()
    base.refused(multi, visit(place()), "there is no image in slot 1")


def test_two_files_for_one_slot(multi, place):
    line = (multi.root / "boot/STARTUP_1").read_text()
    multi.receiver.file("boot/STARTUP_LINUX_1_BOXMODE_12", line + " mode=12")
    assert place()._look().slots[1] == "STARTUP_1"


@pytest.mark.usefixtures("impatient")
def test_the_plug_is_used_only_once(multi, quick_place, monkeypatch):
    """Switching off again and again does not repair a kernel that hangs."""
    plug = base.Plug(multi)
    monkeypatch.setattr(power, "plug_of", lambda device: plug)
    multi.set(hangs=["1"])
    device = quick_place()
    with pytest.raises(NoResult, match="Switch the receiver off and on"):
        device._away = True
        multi.once.write_text((multi.root / "boot/STARTUP_1").read_text())
        multi.power_cut()
        device._go_home()

    assert plug.log == [False, True]


@pytest.mark.usefixtures("impatient")
def test_a_plug_that_does_nothing_is_used_only_once(multi, quick_place, monkeypatch):
    class Wrong(base.Plug):
        def switch(self, on):  # that of another device
            self.log.append(on)

    plug = Wrong(multi)
    monkeypatch.setattr(power, "plug_of", lambda device: plug)
    multi.set(cannot_restart=["1"])
    device = quick_place()
    round = visit(device)
    round.start()
    with pytest.raises(NoResult, match="Switch the receiver off and on"):
        device._go_home()
    assert plug.log == [False, True]

    multi.set(cannot_restart=[])
    round.finish()
    assert clean(multi)
