# SPDX-License-Identifier: GPL-2.0-or-later
"""HDMI switch: choose which receiver a source of pictures sees. docs/capture.md explains it.

This module is off until a conftest.py or a test file turns it on:

    pytest_plugins = ["dvb_testfarm.modules.hdmiswitch"]

Then a test can use the fixture `hdmi`. What switches is an HdmiSwitch. Which one, is up
to the fixture `hdmi_switch`; without one the test is skipped. After the test the input
is chosen again that was chosen before it.
"""

from abc import ABC, abstractmethod

import pytest

from ..outcome import NoResult, Reason
from ..report import evidence

ACTION = "hdmi-switch"  # for `forbidden` in devices.yaml


class HdmiSwitch(ABC):
    """The connection point for whatever chooses an HDMI input.

    Raise NoResult(Reason.CONNECTION, ...) when it cannot be reached. A test does not use
    it directly, but through `Hdmi`. The first input is 1, as on the switch itself.
    """

    inputs = 2  # how many there are

    def open(self):  # noqa: B027 - not every switch has something to do here
        """Get ready."""

    @abstractmethod
    def select(self, number):
        """Choose this input, and return when the switch says that it did."""

    def selected(self):
        """Return the input that is chosen now; None when the switch cannot tell."""
        return None

    def close(self):  # noqa: B027
        """Stop. Also called when `open` failed."""


class PretendHdmiSwitch(HdmiSwitch):
    """A switch that only remembers. `stuck` is one that does nothing."""

    def __init__(self, inputs=4, start=1, stuck=False):
        self.inputs, self.stuck = inputs, stuck
        self.history = [start]

    def select(self, number):
        if not self.stuck:
            self.history.append(number)

    def selected(self):
        return self.history[-1]


class Hdmi:
    """What a test gets.

    allowed   raises an error if this device forbids it
    """

    def __init__(self, switch, allowed=lambda: None):
        self._switch, self._allowed = switch, allowed
        self._before = None
        self._used = False

    @property
    def selected(self):
        """The input that is chosen now; None when the switch cannot tell."""
        return self._switch.selected()

    def select(self, number):
        """Choose an input: 1 is the first."""
        whole = isinstance(number, int) and not isinstance(number, bool)
        if not whole or not 1 <= number <= self._switch.inputs:
            raise ValueError(f"there is no input {number!r}; choose 1 to {self._switch.inputs}")
        self._allowed()
        if not self._used:
            self._before, self._used = self._switch.selected(), True
        evidence.step(f"choose HDMI input {number}")
        self._change(number)

    def _change(self, number):
        self._switch.select(number)
        now = self._switch.selected()
        if now is not None and now != number:
            raise NoResult(
                Reason.ERROR, f"the HDMI switch stays at input {now} instead of {number}"
            )

    def restore(self):
        """Choose the input from before the test. Not possible when the switch cannot tell."""
        if self._used and self._before is not None and self.selected != self._before:
            self._change(self._before)


@pytest.fixture(scope="session")
def hdmi_switch():
    """Return the HdmiSwitch to use. Make a fixture with this name in your conftest.py."""
    pytest.skip("no HDMI switch is connected; see `hdmi_switch` in docs/capture.md")


@pytest.fixture
def hdmi(dut, hdmi_switch):
    """The HDMI switch between the device under test and the source of pictures."""
    chosen = Hdmi(hdmi_switch, allowed=lambda: dut.check_allowed(ACTION))
    try:
        hdmi_switch.open()
        yield chosen
    finally:
        try:
            chosen.restore()
        finally:
            hdmi_switch.close()
