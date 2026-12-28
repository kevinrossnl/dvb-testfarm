# SPDX-License-Identifier: GPL-2.0-or-later
"""Storage that goes away: pull out a usb disk from a distance. docs/recording.md explains it.

This module is off until a conftest.py or a test file turns it on:

    pytest_plugins = ["dvb_testfarm.modules.usbswitch"]

Then a test can use the fixture `usb`. What disconnects the disk is a UsbSwitch. Which
one, is up to the fixture `usb_switch`; without one the test is skipped. On the pc
`PretendUsbSwitch` lets a folder fail, as a disk does that does not answer.

A disk that goes away while something is written to it can lose data for good. So `Usb`
refuses that, unless the test says that it is what it wants. On a receiver only a
disruptive test may do it at all. The disk is always connected again after the test.
"""

import os
from abc import ABC, abstractmethod
from pathlib import PurePosixPath

import pytest

from ..outcome import NoResult, Reason
from ..report import evidence
from ..wait import wait_until

ACTION = "usb-switch"  # for `forbidden` in devices.yaml
STATE = "/opt/dvb-testfarm/unreliable-storage/state"
SIZE = 4096  # of that file; storage.c maps it


class UsbRefused(Exception):
    """The disk stays connected; the message says why."""


class UsbSwitch(ABC):
    """The connection point for whatever connects and disconnects a disk.

    Raise NoResult(Reason.CONNECTION, ...) when it cannot be reached. A test does not
    use it directly, but through `Usb`.
    """

    def open(self):  # noqa: B027 - not every switch has something to do here
        """Get ready."""

    @abstractmethod
    def switch(self, on):
        """Connect or disconnect the disk, and return when the switch says that it did."""

    def close(self):  # noqa: B027
        """Stop. Also called when `open` failed."""


class PretendUsbSwitch(UsbSwitch):
    """For enigma2 on the pc: a folder that fails. Needs `unreliable-storage`.

    The folder stays there, with the names of its files. What a program writes to them or
    reads from them fails with an input/output error.
    """

    def __init__(self, dut, folder="/media/hdd"):
        if not PurePosixPath(folder).is_absolute() or len(os.fsencode(folder)) > SIZE - 2:
            raise ValueError(f"not the full path of a folder: {folder}")
        self._dut, self._folder = dut, str(PurePosixPath(folder))

    def switch(self, on):
        # Not `write`: that empties the file first, and programs have it mapped. The flag is
        # the first byte, so it goes last: never the flag without the right folder.
        name = os.fsencode(self._folder) + b"\0"
        flag = b"\0" if on else b"\1"
        put = f"import os; f = os.open({STATE!r}, os.O_WRONLY); "
        put += f"os.pwrite(f, {name!r}, 1); os.pwrite(f, {flag!r}, 0)"
        done = self._dut.run(["python3", "-c", put])
        if done.code:
            raise NoResult(Reason.ERROR, f"the pretended disk does not work: {done.stderr}")


class Usb:
    """What a test gets: the disk of this device.

    writing   returns what is being written on the device now, as a list of texts
    allowed   raises an error if this device forbids it
    """

    def __init__(self, switch, writing=list, allowed=lambda: None):
        self._switch, self._writing, self._allowed = switch, writing, allowed
        self.connected = True

    def off(self, while_writing=False):
        """Disconnect the disk. Refused as long as something is written, unless that is wanted."""
        self._allowed()
        if not while_writing and (busy := self._writing()):
            raise UsbRefused(
                f"something is being written: {'; '.join(busy)}; say while_writing=True if"
                " the test is about that"
            )
        self._change(False)

    def on(self):
        """Connect the disk again."""
        self._allowed()
        self._change(True)

    def _change(self, on):
        evidence.step(f"{'connect' if on else 'disconnect'} the usb disk")
        # First, so that it is connected again when the switch does not confirm.
        self.connected = False
        self._switch.switch(on)
        self.connected = on

    def wait_until_mounted(self, dut, folder, timeout=60):
        """Wait until a disk is there again after `on`."""
        wait_until(
            lambda: any(
                line.split(" ")[1] == folder
                for line in dut.read("/proc/mounts").decode().splitlines()
            ),
            timeout,
            f"a disk at {folder}",
        )


@pytest.fixture
def usb_switch():
    """Return the UsbSwitch to use. Make a fixture with this name in your conftest.py."""
    pytest.skip("no usb switch is connected; see `usb_switch` in docs/recording.md")


@pytest.fixture
def usb(request, dut, usb_switch):
    """The usb disk of the device under test."""
    from ..needs import Impact
    from ..plugin import needs_of  # that module is there when pytest runs

    writing = list
    if dut.receiver:
        from .power import writing as look

        if needs_of(request.node).impact is not Impact.DISRUPTIVE:
            pytest.fail("a test that disconnects a disk of a receiver must be disruptive")

        def writing():
            return look(dut.ssh)

    disk = Usb(usb_switch, writing, allowed=lambda: dut.check_allowed(ACTION))
    try:
        usb_switch.open()
        yield disk
    finally:
        try:
            if not disk.connected:
                disk._change(True)
        finally:
            usb_switch.close()
