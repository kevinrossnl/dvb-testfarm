# SPDX-License-Identifier: GPL-2.0-or-later
"""Standby and parental control in a test, on a receiver with another system than enigma2."""

import pytest

from dvb_testfarm.places import receiver as module
from dvb_testfarm.systems import ProgramError, System

from .test_round import REVERSIBLE, SAFE, content, controls, of_enigma2


@pytest.fixture
def round(place, visit):
    def make(needs=REVERSIBLE, system=None):
        one = visit(place(), needs)
        if system:
            one.place.system = system
        one.start()
        return one

    return make


def test_in_standby_and_on_again(receiver, round, scripts):
    one = round()
    dut = one.place
    assert dut.asleep() is False
    dut.sleep()
    assert dut.asleep() is True
    assert (receiver.root / "tmp/asleep").exists()
    dut.wake()
    assert dut.asleep() is False
    one.finish()

    assert one.remarks == []
    assert of_enigma2(scripts) == []


def test_nothing_is_asked_of_a_receiver_that_is_like_that_already(receiver, round):
    one = round()
    one.place.wake()
    assert "wake" not in controls(receiver)
    one.place.sleep()
    one.place.sleep()
    assert controls(receiver).count("sleep") == 1
    one.finish()


@pytest.mark.parametrize("before", [False, True])
def test_standby_is_as_before_after_the_test(receiver, round, before):
    if before:
        receiver.file("tmp/asleep", "")
    one = round()
    one.place.wake() if before else one.place.sleep()
    one.finish()
    assert (receiver.root / "tmp/asleep").exists() is before
    assert one.remarks == []


def test_a_safe_test_only_looks(receiver, round):
    one = round(SAFE)
    assert one.place.asleep() is False
    assert one.place.protected() is False
    for change in (one.place.sleep, one.place.wake, lambda: one.place.protect(["one"])):
        with pytest.raises(PermissionError, match='impact="reversible"'):
            change()
    one.finish()
    assert set(controls(receiver)) == {"asleep", "locked"}


def test_standby_that_is_refused_or_never_comes(receiver, round, monkeypatch):
    def refuse(dut):
        raise ProgramError("not now")

    one = round()
    system = one.place.system
    with monkeypatch.context() as context:
        context.setattr(module, "STANDBY_LIMIT", 0.1)
        context.setattr(system, "sleep", lambda dut: None)
        with pytest.raises(ProgramError, match="could not be put in standby: waited"):
            one.place.sleep()
        context.setattr(system, "asleep", lambda dut: True)
        context.setattr(system, "wake", refuse)
        with pytest.raises(ProgramError, match="could not be woken: not now"):
            one.place.wake()
    one.finish()


def test_parental_control_for_one_test(receiver, round, scripts):
    before = content(receiver)
    one = round()
    dut = one.place
    assert dut.protected() is False
    dut.protect(["one", "two"], pin="1234", menus=["setup"])
    assert dut.protected() is True
    assert (receiver.root / "etc/lantern/lock").read_text() == "1234 one two setup\n"
    assert "stop" not in controls(receiver)  # that it needs no restart is up to the system
    one.finish()

    assert one.remarks == []
    assert not (receiver.root / "etc/lantern/lock").exists()
    after = content(receiver)
    changed = {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}
    assert changed == {"etc/lantern/lantern.conf"}  # it counts its starts
    assert of_enigma2(scripts) == []


def test_one_service_is_not_a_list_of_letters(receiver, round):
    one = round()
    with pytest.raises(TypeError, match="a list"):
        one.place.protect("one")
    with pytest.raises(TypeError, match="a list"):
        one.place.protect([], menus="setup")
    with pytest.raises(ValueError, match="nothing to protect"):
        one.place.protect([])
    one.finish()


def test_a_system_without_either_says_so(receiver, round):
    class Bare(System):
        name, program = "lantern", "lanternd"
        start, stop = "lantern-control start", "lantern-control stop"

    one = round(system=Bare())
    dut = one.place
    assert dut.asleep() is None
    assert dut.protected() is None
    for change in (dut.sleep, dut.wake):
        with pytest.raises(ProgramError, match="does not say whether it is in standby"):
            change()
    with pytest.raises(ProgramError, match="lantern has no parental control here"):
        dut.protect(["one"])
    with pytest.raises(ProgramError, match="lantern cannot be woken here"):
        dut.system.wake(dut)
    one.finish()
