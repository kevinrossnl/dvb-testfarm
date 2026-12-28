# SPDX-License-Identifier: GPL-2.0-or-later
"""The serial console of a receiver: what it says before it has a network.

There is no code yet for a certain cable. This is the connection point, and a console
that only pretends. docs/multiboot.md explains it.

    pytest_plugins = ["dvb_testfarm.modules.console"]
"""

import re
import time
from abc import ABC, abstractmethod

import pytest

from .. import allowed
from ..outcome import NoResult, Reason
from ..report import evidence
from ..wait import wait_until

ACTION = "console"  # for `forbidden` in devices.yaml
LARGEST = 1_000_000  # characters that are kept


class Line(ABC):
    """The connection point for whatever is connected to the serial port.

    Raise NoResult(Reason.CONNECTION, ...) when it cannot be reached.
    """

    def open(self):  # noqa: B027 - not every line has something to do here
        """Get ready."""

    @abstractmethod
    def receive(self):
        """Return the bytes that came in since the last call, without waiting."""

    @abstractmethod
    def send(self, data):
        """Put these bytes on the line."""

    def close(self):  # noqa: B027
        """Stop. Also called when `open` failed."""


class PretendLine(Line):
    """A receiver that says what you tell it to, to try a test without hardware.

    `answers` has what it says after a text is sent: {"help\\n": "commands: ..."}.
    """

    def __init__(self, says="", answers=None):
        self.sent = []
        self._waiting = says.encode()
        self._answers = answers or {}

    def say(self, text):
        self._waiting += text.encode()

    def receive(self):
        data, self._waiting = self._waiting, b""
        return data

    def send(self, data):
        self.sent.append(data)
        self.say(self._answers.get(data.decode(), ""))


class Console:
    """What a test gets."""

    def __init__(self, line, allowed=lambda: None):
        self._line, self._allowed = line, allowed
        self.text = ""  # everything so far
        self._read = 0  # up to where `wait_for` has looked

    def _receive(self):
        # Bytes can be damaged on a serial line, above all while the receiver starts.
        self.text += self._line.receive().decode(errors="replace").replace("\r\n", "\n")
        if (extra := len(self.text) - LARGEST) > 0:
            self.text = self.text[extra:]
            self._read = max(0, self._read - extra)

    def wait_for(self, pattern, timeout=60):
        """Wait for a regular expression in what comes after the last match; return the match."""
        wanted = re.compile(pattern)

        def found():
            self._receive()
            return wanted.search(self.text, self._read)

        match = wait_until(found, timeout, f"{pattern!r} on the serial console", interval=0.1)
        self._read = match.end()
        return match

    def send(self, text):
        """Send a text. Add \\n yourself for the enter key."""
        self._allowed()
        evidence.step(f"type {text!r} on the serial console")
        self._line.send(text.encode())

    def finish(self):
        """Take what is still waiting, and return everything."""
        self._receive()
        return self.text


# For the whole run, so that pytest asks for it before it takes a device.
@pytest.fixture(scope="session")
def console_line():
    """Return the Line to use. Make a fixture with this name in your conftest.py."""
    pytest.skip("no serial console is connected; see `console_line` in docs/multiboot.md")


@pytest.fixture
def console(request, dut, console_line):
    """The serial console of the device under test. All of it ends up in the report."""
    opened = Console(console_line, allowed=allowed.check(request, dut, ACTION))
    began = time.time()
    try:
        console_line.open()
        yield opened
    finally:
        try:
            text = opened.finish()
            cleaner = getattr(dut, "cleaner", None)
            name = f"serial console, {time.strftime('%H:%M:%S', time.gmtime(began))} UTC"
            evidence.log(name, cleaner().clean(text) if cleaner else text)
        except NoResult as error:
            if error.reason != Reason.CONNECTION:
                raise
        finally:
            console_line.close()
