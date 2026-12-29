# SPDX-License-Identifier: GPL-2.0-or-later
"""Press keys with a transmitter that is only a list."""

import pytest

from dvb_testfarm.modules.ir import KeyWatch, MuteRefused, Remote, Transmitter, key_name

MODULE = 'pytest_plugins = ["dvb_testfarm.modules.ir"]\n'
TRANSMITTER = (
    MODULE
    + """
import pytest
from dvb_testfarm.modules.ir import Transmitter

class Fake(Transmitter):
    def transmit(self, key, remote, seconds):
        print("signal", key, remote, seconds)

    def close(self):
        print("the transmitter is closed")

@pytest.fixture
def ir_transmitter():
    return Fake()
"""
)
# As a place offers it when the model of the device has a description.
MODEL = {"model.remote": "example", "model.remote.keys": ["KEY_OK", "KEY_MUTE", "KEY_1"]}
# Every way we could think of to ask for mute.
ASK_FOR_MUTE = [
    "KEY_MUTE",
    "mute",
    " Mute ",
    "key_mute",
    "KEY_MIN_INTERESTING",
    "min_interesting",
    113,
    "113",
    "0x71",
    "KEY_113",
]


class Fake(Transmitter):
    def __init__(self):
        self.sent = []

    def transmit(self, key, remote, seconds):
        self.sent.append((key, remote, seconds))


def test_press():
    transmitter = Fake()
    remote = Remote(transmitter, ["KEY_OK", "KEY_1"], "example")

    remote.press("ok")
    remote.press("KEY_1", seconds=2)

    assert transmitter.sent == [("KEY_OK", "example", 0), ("KEY_1", "example", 2)]
    assert [press.key for press in remote.pressed] == ["KEY_OK", "KEY_1"]


def test_only_keys_of_the_model():
    transmitter = Fake()

    with pytest.raises(ValueError, match="has no KEY_TV"):
        Remote(transmitter, ["KEY_OK"]).press("KEY_TV")
    assert transmitter.sent == []


@pytest.mark.parametrize("key", ASK_FOR_MUTE)
def test_mute_is_never_sent(key):
    transmitter = Fake()
    remote = Remote(transmitter, ["KEY_OK", "KEY_MUTE", "KEY_MIN_INTERESTING"])

    assert remote.keys == ["KEY_OK"]
    with pytest.raises(MuteRefused):
        remote.press(key)
    with pytest.raises(MuteRefused):  # around the module, with the transmitter itself
        transmitter.press(key)
    assert transmitter.sent == []


@pytest.mark.parametrize("key", [352, 113.0, None, "", "KEY OK", "ok;mute", b"KEY_OK"])
def test_not_a_name(key):
    with pytest.raises(ValueError):
        key_name(key)


def test_off_by_default(farm):
    farm.device("desk")
    result = farm.run("def test_it(dut, ir): pass")

    result.stdout.fnmatch_lines(["*fixture 'ir' not found*"])


def test_skipped_without_a_transmitter(farm):
    farm.device("desk", script={"properties": MODEL})
    farm.run(MODULE + "def test_it(dut, ir): pass")

    case = farm.cases["it"]
    assert case.tags == ["skipped"]
    assert "no infrared transmitter is connected" in case.message
    assert "desk prepare" not in farm.journal


def test_skipped_when_the_keys_are_not_known(farm):
    farm.device("desk", model="example")
    farm.run(TRANSMITTER + "def test_it(dut, ir): pass")

    case = farm.cases["it"]
    assert case.outcome == "skipped"
    assert "the keys of the remote control of example are not known" in case.message


def test_all_keys_of_the_model_are_in_the_report(farm):
    farm.device("desk", script={"properties": MODEL})
    farm.run(
        TRANSMITTER
        + """
def test_it(dut, ir):
    for key in ir.keys:
        ir.press(key, seconds=3)
    assert False, "on purpose"
""",
        "--dut-report=out",
    )

    assert farm.cases["it"].outcome == "failed"
    report = (farm.path / "out/report.html").read_text()
    assert "signal KEY_OK example 3\nsignal KEY_1 example 3\n" in report
    assert "press KEY_OK for 3 s" in report  # as a step
    assert "  KEY_OK for 3 s\n" in report  # with the time
    assert "KEY_MUTE" not in report
    assert "the transmitter is closed" in report


def test_a_device_can_forbid_it(farm):
    farm.device("desk", script={"properties": MODEL}, forbidden=["ir"])
    farm.run(TRANSMITTER + "def test_it(dut, ir): ir.press('ok')")

    assert farm.cases["it"].outcome == "failed"
    assert "desk forbids ir" in farm.cases["it"].message


class Enigma2:
    """Answers as enigma2 does, one answer a time."""

    def __init__(self, *answers):
        self.answers = list(answers)

    def python(self, source):
        return self.answers.pop(0) if "result" in source else None


def test_keys_that_enigma2_gets():
    ok = [["KEY_OK", 0], ["KEY_OK", 1]]
    device = Enigma2([], ok[:1], ok, [*ok, ["KEY_1", 0], ["KEY_1", 2], ["KEY_1", 1]])

    with KeyWatch(device) as watch:
        assert watch.wait_for_key() == ["KEY_OK"]  # not before it is released
        assert watch.wait_for_key() == ["KEY_1"]


@pytest.mark.parametrize("end", [1, 5])
def test_the_end_of_a_long_press(end):
    """openATV says flagStop (5) instead of flagBreak (1) when a key was held."""

    class Dut:
        def python(self, code):
            return [["KEY_OK", 0], ["KEY_OK", 3], ["KEY_OK", end]] if "result" in code else None

    with KeyWatch(Dut()) as watch:
        assert watch.wait_for_key(timeout=1) == ["KEY_OK"]
