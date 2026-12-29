# SPDX-License-Identifier: GPL-2.0-or-later
"""Infrared: press the keys of the remote control of a receiver. docs/remote.md explains it.

This module is off until a conftest.py or a test file turns it on:

    pytest_plugins = ["dvb_testfarm.modules.ir"]

Then a test can use the fixture `ir`. What sends the signal is a Transmitter.
Which one, is up to the fixture `ir_transmitter`; without one the test is skipped.

Which keys there are comes from the description of the model (`remote.keys`).
Mute is never sent, also when that description or a test asks for it.
"""

import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest

from .. import allowed
from ..report import evidence
from ..wait import wait_until

ACTION = "ir"  # for `forbidden` in devices.yaml
KEYS, REMOTE = "model.remote.keys", "model.remote"  # what a place offers, from the model

KEY = re.compile(r"[A-Z0-9_]+")
# KEY_MIN_INTERESTING is another name that Linux has for the same number.
MUTE = {"KEY_MUTE", "KEY_MIN_INTERESTING"}
MUTE_NUMBERS = {"113", "0X71"}


class MuteRefused(Exception):
    """Somebody tries to mute a device. That never happens here, whoever asks."""


def key_name(key):
    """Return the full name of a key: `ok` and `KEY_OK` are both KEY_OK.

    A number is refused: it says nothing to a reader, and mute could hide in it.
    """
    name = str(key).strip().upper().removeprefix("KEY_")
    if f"KEY_{name}" in MUTE or name in MUTE_NUMBERS:
        raise MuteRefused(f"{key!r} is mute, and mute is never sent")
    if not isinstance(key, str) or not KEY.fullmatch(name):
        raise ValueError(f"give the name of a key, such as KEY_OK, not {key!r}")
    return f"KEY_{name}"


class Transmitter(ABC):
    """The connection point for whatever sends the infrared signal.

    Raise NoResult(Reason.CONNECTION, ...) when it cannot be reached. `press` is
    for the test; write `transmit`. How a key looks as a signal is up to you.
    """

    def open(self):  # noqa: B027 - not every transmitter has something to do here
        """Get ready."""

    @abstractmethod
    def transmit(self, key, remote, seconds):
        """Send one key, such as KEY_OK, and return when it is released.

        `remote` is the name of the remote control in the description of the
        model, or None. `seconds` is how long to hold the key; 0 is a short press.
        """

    def close(self):  # noqa: B027
        """Stop. Also called when `open` failed."""

    def press(self, key, remote=None, seconds=0):
        """Press a key, unless it is mute."""
        self.transmit(key_name(key), remote, seconds)


@dataclass(frozen=True)
class Press:
    time: float  # seconds since 1970
    key: str
    seconds: float

    def __str__(self):
        moment = datetime.fromtimestamp(self.time, UTC).strftime("%H:%M:%S.%f")[:-3]
        return f"{moment}  {self.key}" + (f" for {self.seconds:g} s" if self.seconds else "")


class Remote:
    """What a test gets: the remote control of this model."""

    def __init__(self, transmitter, keys, name=None, allowed=lambda: None):
        self.keys = [key for key in keys if key not in MUTE]
        self.name = name
        self.pressed = []
        self._transmitter = transmitter
        self._allowed = allowed  # raises an error if this device forbids it

    def press(self, key, seconds=0):
        """Press a key that this remote control has, and hold it for some seconds."""
        name = key_name(key)
        if name not in self.keys:
            raise ValueError(
                f"the remote control {self.name or ''} has no {name}".replace("  ", " ")
            )
        self._allowed()
        evidence.step(f"press {name}" + (f" for {seconds:g} s" if seconds else ""))
        self.pressed.append(Press(time.time(), name, seconds))
        self._transmitter.press(name, self.name, seconds)


# For the whole run, so that pytest asks for it before it takes a device.
@pytest.fixture(scope="session")
def ir_transmitter():
    """Return the Transmitter to use. Make a fixture with this name in your conftest.py."""
    pytest.skip("no infrared transmitter is connected; see `ir_transmitter` in docs/remote.md")


@pytest.fixture
def ir(request, dut, ir_transmitter):
    """The remote control of the device under test. All presses end up in the report."""
    offered = dut.offered
    if not offered.get(KEYS):
        model = dut.device.model or "this device"
        pytest.skip(f"the keys of the remote control of {model} are not known (`remote.keys`)")
    remote = Remote(
        ir_transmitter,
        offered[KEYS],
        offered.get(REMOTE),
        allowed=allowed.check(request, dut, ACTION),
    )
    try:
        ir_transmitter.open()
        yield remote
        evidence.log("infrared", as_text(remote.pressed))
    finally:
        ir_transmitter.close()


def as_text(presses):
    """Return what was pressed as a log, with the day in front."""
    if not presses:
        return "nothing was pressed"
    day = datetime.fromtimestamp(presses[0].time, UTC)
    return "\n".join([f"{day:%Y-%m-%d}, UTC", *map(str, presses)])


# What enigma2 makes of it

# In front of everything that listens to keys. It keeps them to itself, so that
# pressing all keys changes nothing.
LISTEN = """
import sys
from enigma import eActionMap
from keyids import KEYIDS

names = {number: name for name, number in KEYIDS.items()}
seen = []

def listen(key, flag):
    seen.append([names.get(key, str(key)), flag])
    return 1

eActionMap.getInstance().bindAction("", -sys.maxsize - 1, listen)
sys.dvb_testfarm_keys = seen, listen
"""

SEEN = "import sys; result = sys.dvb_testfarm_keys[0]"

RELEASED = (1, 5)  # flagBreak and flagStop of openATV: the end of a long press

STOP = """
import sys
from enigma import eActionMap

eActionMap.getInstance().unbindAction("", sys.dvb_testfarm_keys[1])
del sys.dvb_testfarm_keys
"""


class KeyWatch:
    """Which keys enigma2 gets, by their name in enigma2. Needs `enigma2.python`.

    with KeyWatch(dut) as watch:
        ir.press("KEY_OK")
        assert watch.wait_for_key() == ["KEY_OK"]
    """

    def __init__(self, dut):
        self.dut = dut
        self._read = 0

    def __enter__(self):
        self.dut.python(LISTEN)
        return self

    def __exit__(self, *error):
        self.dut.python(STOP)

    def wait_for_key(self, timeout=5):
        """Wait until a key is released. Return the names of all keys since the last call."""

        def released():
            seen = self.dut.python(SEEN)[self._read :]
            return seen if any(flag in RELEASED for _, flag in seen) else None

        seen = wait_until(released, timeout, "a key in enigma2", interval=0.1)
        self._read += len(seen)
        return list(dict.fromkeys(name for name, _ in seen))
