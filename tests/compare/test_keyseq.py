# SPDX-License-Identifier: GPL-2.0-or-later
"""Keys come at their moment, on an enigma2 that only pretends, with a clock that does too."""

import re
import types

import pytest
from screens import fake_enigma2
from screens.conftest import make  # noqa: F401  (a fixture)

from dvb_testfarm.crash import Enigma2Crash
from dvb_testfarm.keyseq import CrashedInRounds, Keys, KeySequence
from dvb_testfarm.places.pc import Enigma2Error
from dvb_testfarm.report import evidence

TEXT = "exit +120 exit +80 exit:long +500 5"


@pytest.mark.parametrize("text", ["ok", "+300 ok", TEXT, "5 +0 5"])
def test_a_sequence_is_a_text(text):
    assert str(KeySequence.parse(text)) == text


def test_moments():
    assert KeySequence.parse("+10 " + TEXT).moments() == [10, 130, 210, 710]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "must end with a key"),
        ("ok +10", "must end with a key"),
        ("ok exit", "no time before 'exit'"),
        ("ok +10 +20 exit", "two times in a row"),
        ("ok +1.5 exit", r"not a key or a time such as \+120: '\+1.5'"),
        ("OK", "not a key"),
        ("ok:short", "not a key"),
    ],
)
def test_mistakes(text, message):
    with pytest.raises(ValueError, match=message):
        KeySequence.parse(text)


class Clock:
    """The time and the timers inside the pretended enigma2."""

    def __init__(self):
        self.now = 1000.0
        self.timers = []
        self.busy = {}  # by the number of a key: seconds that enigma2 needs for it
        clock = self

        class Timer:
            def __init__(self):
                self.callback = []

            def start(self, ms, once):
                assert once
                clock.timers.append((clock.now + ms / 1000, self))

        self.Timer = Timer

    def run(self):
        while self.timers:
            self.timers.sort(key=lambda one: one[0])
            due, timer = self.timers.pop(0)
            self.now = max(self.now, due)
            for call in timer.callback:
                call()


class Place(fake_enigma2.FakePlace):
    """Runs the timers after every question, and ends enigma2 with a key if asked."""

    ends_at = None  # the number of the press that ends it
    ended = False

    def __init__(self, device):
        super().__init__(device)
        self.clock = Clock()
        self.pressed = []
        self.starts = 0

    def python(self, source, timeout=60):
        real = fake_enigma2.fake_modules

        def modules(session):
            found = real(session)
            found["enigma"].eTimer = self.clock.Timer
            press = found["enigma"].eActionMap.keyPressed

            def key_pressed(remote, number, flag):
                self.pressed.append((round(self.clock.now * 1000) % 1_000_000, number, flag))
                if len(self.pressed) == self.ends_at:
                    self.ended = True
                    raise SystemExit
                self.clock.now += self.clock.busy.get(number, 0)
                press(remote, number, flag)

            found["enigma"].eActionMap.keyPressed = staticmethod(key_pressed)
            found["time"] = types.SimpleNamespace(monotonic=lambda: self.clock.now)
            return found

        fake_enigma2.fake_modules = modules
        try:
            result = super().python(source, timeout)
            self.clock.run()
        except SystemExit:
            self.clock.timers.clear()
        finally:
            fake_enigma2.fake_modules = real
        if self.ended:
            raise Enigma2Error("enigma2 ended with exit code 139")
        return result

    def start_enigma2(self):
        super().start_enigma2()
        self.ended, self.starts = False, self.starts + 1


class Receiver(Place):
    receiver = True


@pytest.fixture
def keys(make, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr("dvb_testfarm.keyseq.JOURNAL", str(tmp_path / "journal"))
    return Keys(make(Place))


def number(name):
    return fake_enigma2.KEYIDS[f"KEY_{name}"]


def test_every_key_comes_at_its_moment(keys):
    keys.dut.session.open(fake_enigma2.Menu)

    pressed = keys.play("down +120 exit:long +30 down")

    exits, downs = number("EXIT"), number("DOWN")
    assert keys.dut.pressed == [
        (0, downs, 0),
        (0, downs, 1),
        (120, exits, 0),
        (120, exits, 3),
        (120, exits, 1),
        (150, downs, 0),
        (150, downs, 1),
    ]
    assert [(press.planned, press.at) for press in pressed] == [(0, 0), (120, 120), (150, 150)]
    assert {press.screen for press in pressed} == {"Menu"}


def test_a_late_key_does_not_delay_the_next_ones(keys):
    keys.dut.clock.busy = {number("DOWN"): 0.1}  # for each of the two flags

    pressed = keys.play("down +50 ok +350 exit")

    assert [round(press.at) for press in pressed] == [0, 200, 400]


def test_a_key_that_enigma2_does_not_know(keys):
    with pytest.raises(ValueError, match="no such key: KEY_NOTHING"):
        keys.play("down +10 nothing")
    assert keys.dut.pressed == []


def test_a_crash(keys):
    with pytest.raises(Enigma2Crash, match="has no attribute 'nothing'"):
        keys.play("down +10 5")


def test_never_mute_on_a_receiver(make):  # noqa: F811
    with pytest.raises(ValueError, match="MUTE is never sent"):
        Keys(make(Receiver)).play("mute")


def test_rounds_without_a_crash(keys, monkeypatch):
    logs, prepared = {}, []
    monkeypatch.setattr(evidence, "log", lambda name, text: logs.update({name: text}))

    done = keys.rounds(3, "down +120 down", prepare=lambda: prepared.append(1))

    assert (done.total, done.crashes, len(prepared)) == (3, {}, 3)
    assert "crashed in 0 of 3 rounds" in logs["key presses"]
    assert "No key came more than 0 ms late." in logs["key presses"]


def test_rounds_go_on_after_a_crash(keys, monkeypatch):
    logs = {}
    monkeypatch.setattr(evidence, "log", lambda name, text: logs.update({name: text}))
    keys.dut.ends_at = 7  # the second key of the second round

    with pytest.raises(CrashedInRounds) as caught:
        keys.rounds(3, "down +120 down", prepare=lambda: None)

    found = caught.value.rounds
    assert (found.total, list(found.crashes)) == (3, [2])
    assert "crashed in 1 of 3 rounds\nfirst in round 2, of: down +120 down\n" in str(caught.value)
    assert "exit code 139" in str(caught.value)
    assert keys.dut.starts == 1
    assert len(found.presses[2]) == 2  # known, although enigma2 is gone
    assert re.search(
        r"round 2, crashed: down \+120 down\n.*\n +0 +0 +down +Menu\n", logs["key presses"]
    )


def test_every_round_plays_the_next_sequence(keys, monkeypatch):
    steps = []
    monkeypatch.setattr(evidence, "step", steps.append)

    done = keys.rounds(5, ["down", "down +10 down", "down +20 down"], prepare=lambda: None)

    moments = [[press.planned for press in one] for one in done.presses.values()]
    assert moments == [[0], [0, 10], [0, 20], [0], [0, 10]]
    assert [step.split()[0] for step in steps] == ["2", "2", "1"]
    assert steps[2].endswith("in ms: down +20 down")


def test_at_least_one_round(keys):
    with pytest.raises(ValueError, match="at least one round"):
        keys.rounds(0, "ok", prepare=lambda: None)


def test_the_report_has_what_it_takes_to_repeat(keys, monkeypatch):
    steps = []
    monkeypatch.setattr(evidence, "step", steps.append)
    for _ in range(2):  # each time the keys close one
        keys.dut.session.open(fake_enigma2.Menu)

    first = keys.play("+20 down +120 exit:long +35 down")
    keys.play(steps[0].partition(": ")[2])

    assert steps[0] == steps[1]
    before, again = keys.dut.pressed[:7], keys.dut.pressed[7:]
    began = again[0][0] - before[0][0]
    assert again == [(moment + began, key, flag) for moment, key, flag in before]
    assert [press.planned for press in first] == [20, 140, 175]
