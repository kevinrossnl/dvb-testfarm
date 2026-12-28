# SPDX-License-Identifier: GPL-2.0-or-later
"""Choose an HDMI input with a switch that only remembers."""

import pytest

from dvb_testfarm.modules.capture import Capture, PretendSource, State, Store
from dvb_testfarm.modules.hdmiswitch import Hdmi, HdmiSwitch, PretendHdmiSwitch
from dvb_testfarm.outcome import NoResult

from . import pictures as made

MODULE = 'pytest_plugins = ["dvb_testfarm.modules.hdmiswitch"]\n'
SWITCH = (
    MODULE
    + """
import pytest
from dvb_testfarm.modules.hdmiswitch import PretendHdmiSwitch

class Fake(PretendHdmiSwitch):
    def select(self, number):
        super().select(number)
        print("input", number)

    def close(self):
        print("closed at", self.selected())

@pytest.fixture(scope="session")
def hdmi_switch():
    return Fake(start=3)
"""
)


def test_select_and_restore():
    switch = PretendHdmiSwitch(start=3)
    hdmi = Hdmi(switch)

    hdmi.select(1)
    hdmi.select(2)
    assert hdmi.selected == 2
    hdmi.restore()
    assert switch.history == [3, 1, 2, 3]


def test_nothing_to_restore():
    switch = PretendHdmiSwitch(start=3)
    hdmi = Hdmi(switch)
    hdmi.restore()
    hdmi.select(3)
    hdmi.restore()

    assert switch.history == [3, 3]


@pytest.mark.parametrize("number", [0, 5, -1, "1", True, 1.0, None])
def test_no_such_input(number):
    switch = PretendHdmiSwitch(inputs=4)
    with pytest.raises(ValueError, match="choose 1 to 4"):
        Hdmi(switch).select(number)
    assert switch.history == [1]


def test_a_switch_that_does_nothing():
    with pytest.raises(NoResult, match="stays at input 1 instead of 2"):
        Hdmi(PretendHdmiSwitch(stuck=True)).select(2)


def test_a_switch_that_cannot_tell():
    class Silent(HdmiSwitch):
        sent = []

        def select(self, number):
            self.sent.append(number)

    hdmi = Hdmi(Silent())
    hdmi.select(2)
    hdmi.restore()

    assert (Silent.sent, hdmi.selected) == ([2], None)


def test_the_source_sees_the_chosen_input(tmp_path):
    switch = PretendHdmiSwitch(inputs=2)
    screens = {1: made.png(made.menu()), 2: None}
    capture = Capture(PretendSource(lambda: screens[switch.selected()]), Store(tmp_path / "kept"))

    assert capture.look().state is State.PICTURE
    Hdmi(switch).select(2)
    assert capture.look().state is State.NO_SIGNAL


def test_off_by_default(farm):
    farm.device("desk")
    result = farm.run("def test_it(dut, hdmi): pass")

    result.stdout.fnmatch_lines(["*fixture 'hdmi' not found*"])


def test_skipped_without_a_switch(farm):
    farm.device("desk")
    farm.run(MODULE + "def test_it(dut, hdmi): pass")

    case = farm.cases["it"]
    assert case.outcome == "skipped"
    assert "no HDMI switch is connected" in case.message
    assert "desk prepare" not in farm.journal


def test_a_device_can_forbid_it(farm):
    farm.device("desk", forbidden=["hdmi-switch"])
    farm.run(SWITCH + "def test_it(dut, hdmi): hdmi.select(1)")

    assert "desk forbids hdmi-switch" in farm.cases["it"].message


def test_back_after_a_failed_test(farm):
    farm.device("desk")
    farm.run(
        SWITCH + "def test_it(dut, hdmi):\n    hdmi.select(1)\n    assert False",
        "--dut-report=out",
    )

    assert farm.cases["it"].outcome == "failed"
    report = (farm.path / "out/report.html").read_text()
    assert "choose HDMI input 1" in report  # as a step
    assert "input 1" in report and "input 3" in report and "closed at 3" in report
