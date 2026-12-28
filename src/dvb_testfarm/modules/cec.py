# SPDX-License-Identifier: GPL-2.0-or-later
"""CEC: read and send the messages between a tv and a receiver. docs/remote.md explains it.

This module is off until a conftest.py or a test file turns it on:

    pytest_plugins = ["dvb_testfarm.modules.cec"]

Then a test can use the fixture `cec`. What reads the messages is an Observer.
Which one, is up to the fixture `cec_observer`; without one the test is skipped.
"""

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest

from .. import allowed
from ..report import evidence
from ..wait import wait_until

ACTION = "cec"  # for `forbidden` in devices.yaml
BROADCAST = 15
LONGEST = 16  # bytes in a frame, with the byte that holds both addresses

# Who can be at the line, by logical address.
ROLES = {
    0: "tv",
    1: "recorder 1",
    2: "recorder 2",
    3: "tuner 1",
    4: "playback 1",
    5: "audio system",
    6: "tuner 2",
    7: "tuner 3",
    8: "playback 2",
    9: "recorder 3",
    10: "tuner 4",
    11: "playback 3",
    12: "backup 1",
    13: "backup 2",
    14: "specific use",
    15: "all",
}

# The names of the HDMI specification, in lower case.
OPCODES = {
    0x00: "feature abort",
    0x04: "image view on",
    0x05: "tuner step increment",
    0x06: "tuner step decrement",
    0x07: "tuner device status",
    0x08: "give tuner device status",
    0x09: "record on",
    0x0A: "record status",
    0x0B: "record off",
    0x0D: "text view on",
    0x0F: "record tv screen",
    0x1A: "give deck status",
    0x1B: "deck status",
    0x32: "set menu language",
    0x33: "clear analogue timer",
    0x34: "set analogue timer",
    0x35: "timer status",
    0x36: "standby",
    0x41: "play",
    0x42: "deck control",
    0x43: "timer cleared status",
    0x44: "user control pressed",
    0x45: "user control released",
    0x46: "give osd name",
    0x47: "set osd name",
    0x64: "set osd string",
    0x67: "set timer program title",
    0x70: "system audio mode request",
    0x71: "give audio status",
    0x72: "set system audio mode",
    0x7A: "report audio status",
    0x7D: "give system audio mode status",
    0x7E: "system audio mode status",
    0x80: "routing change",
    0x81: "routing information",
    0x82: "active source",
    0x83: "give physical address",
    0x84: "report physical address",
    0x85: "request active source",
    0x86: "set stream path",
    0x87: "device vendor id",
    0x89: "vendor command",
    0x8A: "vendor remote button down",
    0x8B: "vendor remote button up",
    0x8C: "give device vendor id",
    0x8D: "menu request",
    0x8E: "menu status",
    0x8F: "give device power status",
    0x90: "report power status",
    0x91: "get menu language",
    0x92: "select analogue service",
    0x93: "select digital service",
    0x97: "set digital timer",
    0x99: "clear digital timer",
    0x9A: "set audio rate",
    0x9D: "inactive source",
    0x9E: "cec version",
    0x9F: "get cec version",
    0xA0: "vendor command with id",
    0xA1: "clear external timer",
    0xA2: "set external timer",
    0xA5: "give features",
    0xA6: "report features",
    0xC0: "initiate arc",
    0xC1: "report arc initiated",
    0xC2: "report arc terminated",
    0xC3: "request arc initiation",
    0xC4: "request arc termination",
    0xC5: "terminate arc",
    0xF8: "cdc message",
    0xFF: "abort",
}
NUMBERS = {name: opcode for opcode, name in OPCODES.items()}

# These carry a text, such as the name that somebody gave a tv. It can be the name
# of a room, so the report only says how long it is.
TEXTS = (0x47, 0x64, 0x67)

PRESSED = 0x44
MUTE_KEYS = (0x43, 0x65)  # "mute" and "mute function"


class MuteRefused(Exception):
    """Somebody tries to mute a device. That never happens here, whoever asks."""


@dataclass(frozen=True)
class Message:
    """One message: when, from whom, to whom and what."""

    time: float  # seconds since 1970
    frame: bytes  # as it is on the line: both addresses, the opcode and its data
    sent: bool = False  # by the test, and not seen on the line

    def __post_init__(self):
        if not 1 <= len(self.frame) <= LONGEST:
            raise ValueError(f"a message has 1 to {LONGEST} bytes, not {len(self.frame)}")

    @property
    def sender(self):
        return self.frame[0] >> 4

    @property
    def to(self):
        return self.frame[0] & 0x0F

    @property
    def opcode(self):
        """The number of the message; None if somebody only asks who is there."""
        return self.frame[1] if len(self.frame) > 1 else None

    @property
    def data(self):
        return self.frame[2:]

    @property
    def name(self):
        if self.opcode is None:
            return "poll"
        return OPCODES.get(self.opcode, f"unknown 0x{self.opcode:02X}")

    def __str__(self):
        moment = datetime.fromtimestamp(self.time, UTC).strftime("%H:%M:%S.%f")[:-3]
        origin = ROLES[self.sender] + (" (test)" if self.sent else "")
        shown = self.frame.hex(" ")
        if self.opcode in TEXTS:
            shown = f"{self.frame[:2].hex(' ')} and {len(self.data)} bytes of text"
        return f"{moment}  {origin} > {ROLES[self.to]}: {self.name}  [{shown}]"


def make_frame(name, *data, sender=0, to=BROADCAST):
    """Return the bytes of a message; `name` is one of OPCODES, or a number."""
    opcode = NUMBERS.get(name, name)
    if isinstance(opcode, bool) or not isinstance(opcode, int):
        raise ValueError(f"there is no CEC message {name!r}")
    if sender not in ROLES or to not in ROLES:
        raise ValueError("an address is a number from 0 to 15")
    return bytes([sender << 4 | to, opcode, *data])


class Observer(ABC):
    """The connection point for whatever is at the CEC line.

    Raise NoResult(Reason.CONNECTION, ...) when it cannot be reached. `send` is
    for the test; write `transmit`.
    """

    def open(self):  # noqa: B027 - not every observer has something to do here
        """Start listening. Messages from before this moment do not count."""

    @abstractmethod
    def receive(self):
        """Return what came in since the last call, as a list of (time, frame).

        The time is of the moment that it was on the line, in seconds since 1970 by
        the clock of this computer.
        """

    @abstractmethod
    def transmit(self, frame):
        """Put these bytes on the line."""

    def close(self):  # noqa: B027
        """Stop. Also called when `open` failed."""

    def send(self, frame):
        """Send a frame, unless it would mute something."""
        frame = bytes(frame)
        if len(frame) > 2 and frame[1] == PRESSED and frame[2] in MUTE_KEYS:
            raise MuteRefused("this CEC message presses mute, and that is never sent")
        self.transmit(frame)


class Cec:
    """What a test gets: all messages so far, and a way to send one."""

    def __init__(self, observer, allowed=lambda: None):
        self.observer = observer
        self._allowed = allowed  # raises an error if this device forbids it
        self._messages = []

    @property
    def messages(self):
        """Everything so far, in the order of time."""
        self._messages += [
            Message(moment, bytes(frame)) for moment, frame in self.observer.receive()
        ]
        self._messages.sort(key=lambda message: message.time)
        return list(self._messages)

    def send(self, name, *data, sender=0, to=BROADCAST):
        """Send a message, as the tv unless `sender` says otherwise. Return it."""
        frame = make_frame(name, *data, sender=sender, to=to)
        message = Message(time.time(), frame, sent=True)
        self._allowed()
        self.observer.send(frame)
        self._messages.append(message)
        return message

    def find(self, name, *data, sender=None, to=None, after=None):
        """Return the messages from the line that fit. `after` is an earlier message.

        With `data`, the message must have exactly that data.
        """
        opcode = NUMBERS.get(name, name)
        return [
            message
            for message in self.messages
            if not message.sent
            and message.opcode == opcode
            and (not data or message.data == bytes(data))
            and sender in (None, message.sender)
            and to in (None, message.to)
            and (after is None or message.time > after.time)
        ]

    def wait_for(self, name, *data, timeout=10, **fields):
        """Wait for a message that fits, as in `find`, and return the first one."""
        found = wait_until(
            lambda: self.find(name, *data, **fields),
            timeout,
            f"the CEC message {name!r}",
            interval=0.1,
        )
        return found[0]


# For the whole run, so that pytest asks for it before it takes a device.
@pytest.fixture(scope="session")
def cec_observer():
    """Return the Observer to use. Make a fixture with this name in your conftest.py."""
    pytest.skip("no CEC observer is connected; see `cec_observer` in docs/remote.md")


@pytest.fixture
def cec(request, dut, cec_observer):
    """The CEC line of the device under test. All messages end up in the report."""
    line = Cec(cec_observer, allowed=allowed.check(request, dut, ACTION))
    try:
        cec_observer.open()
        yield line
        evidence.log("CEC", as_text(line.messages))
    finally:
        cec_observer.close()


def as_text(messages):
    """Return the messages as a log, with the day in front."""
    if not messages:
        return "no messages"
    day = datetime.fromtimestamp(messages[0].time, UTC)
    return "\n".join([f"{day:%Y-%m-%d}, UTC", *map(str, messages)])
