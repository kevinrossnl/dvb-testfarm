# SPDX-License-Identifier: GPL-2.0-or-later
"""Read, name and send CEC messages, with an observer that is only a list."""

import pytest

from dvb_testfarm.modules.cec import Cec, Message, MuteRefused, Observer, make_frame

MODULE = 'pytest_plugins = ["dvb_testfarm.modules.cec"]\n'
OBSERVER = (
    MODULE
    + """
import time
import pytest
from dvb_testfarm.modules.cec import Observer

class Fake(Observer):
    def open(self):
        self.line = [(1767225600.25, bytes.fromhex("308c"))]

    def receive(self):
        line, self.line = self.line, []
        return line

    def transmit(self, frame):
        self.line.append((time.time() + 1, bytes.fromhex("309001")))

    def close(self):
        print("the observer is closed")

@pytest.fixture
def cec_observer():
    return Fake()
"""
)


class Fake(Observer):
    def __init__(self, *line):
        self.line, self.sent = list(line), []

    def receive(self):
        line, self.line = self.line, []
        return line

    def transmit(self, frame):
        self.sent.append(frame)


@pytest.mark.parametrize(
    ("frame", "text"),
    [
        ("3f821000", "tuner 1 > all: active source  [3f 82 10 00]"),
        ("0336", "tv > tuner 1: standby  [03 36]"),
        ("04", "tv > playback 1: poll  [04]"),
        ("0f4754756e65", "tv > all: set osd name  [0f 47 and 4 bytes of text]"),
        ("35fe01", "tuner 1 > audio system: unknown 0xFE  [35 fe 01]"),
    ],
)
def test_text_of_a_message(frame, text):
    message = Message(1767225600.25, bytes.fromhex(frame))

    assert str(message) == f"00:00:00.250  {text}"


def test_parts_of_a_message():
    message = Message(0, bytes.fromhex("3f821000"))

    assert (message.sender, message.to, message.opcode, message.data) == (3, 15, 0x82, b"\x10\x00")


@pytest.mark.parametrize("frame", [b"", bytes(17)])
def test_not_a_message(frame):
    with pytest.raises(ValueError, match="1 to 16 bytes"):
        Message(0, frame)


def test_make_a_frame():
    assert make_frame("set stream path", 0x10, 0x00) == bytes.fromhex("0f861000")
    assert make_frame(0x36, sender=3, to=0) == bytes.fromhex("3036")


@pytest.mark.parametrize(
    ("name", "fields"), [("stand by", {}), (True, {}), ("standby", {"to": 16}), (0x100, {})]
)
def test_a_frame_that_does_not_exist(name, fields):
    with pytest.raises(ValueError):
        make_frame(name, **fields)


def test_send_is_kept_and_told_apart():
    observer = Fake()
    cec = Cec(observer)

    message = cec.send("standby", to=3)

    assert observer.sent == [bytes.fromhex("0336")]
    assert cec.messages == [message]
    assert "tv (test) > tuner 1: standby" in str(message)
    assert cec.find("standby") == []  # only what somebody else says


def test_messages_are_in_the_order_of_time():
    cec = Cec(Fake((5, b"\x30\x36"), (2, b"\x30\x8c")))

    assert [message.time for message in cec.messages] == [2, 5]


def test_find():
    cec = Cec(Fake((1, b"\x3f\x82\x10\x00"), (2, b"\x4f\x82\x20\x00"), (3, b"\x3f\x82\x10\x00")))
    first, second, third = cec.messages

    assert cec.find("active source", sender=3) == [first, third]
    assert cec.find(0x82, 0x20, 0x00) == [second]
    assert cec.find("active source", after=first, to=15) == [second, third]
    assert cec.find("active source", to=0) == []


def test_wait_for():
    cec = Cec(Fake((1, b"\x30\x36")))

    assert cec.wait_for("standby").time == 1
    with pytest.raises(TimeoutError, match="'active source'"):
        cec.wait_for("active source", timeout=0)


@pytest.mark.parametrize("key", [0x43, 0x65])
def test_mute_is_never_sent(key):
    observer = Fake()

    with pytest.raises(MuteRefused):
        Cec(observer).send("user control pressed", key, to=3)
    with pytest.raises(MuteRefused):  # around the module, with the bytes themselves
        observer.send(bytes([0x03, 0x44, key]))
    assert observer.sent == []


def test_another_key_is_sent():
    observer = Fake()

    Cec(observer).send("user control pressed", 0x01, to=3)

    assert observer.sent == [bytes.fromhex("034401")]


def test_off_by_default(farm):
    farm.device("desk")
    result = farm.run("def test_it(dut, cec): pass")

    result.stdout.fnmatch_lines(["*fixture 'cec' not found*"])


def test_skipped_without_an_observer(farm):
    farm.device("desk")
    farm.run(MODULE + "def test_it(dut, cec): pass", "-p", "no:cacheprovider")

    case = farm.cases["it"]
    assert case.tags == ["skipped"]
    assert "no CEC observer is connected" in case.message
    assert farm.journal == ["desk close"] or farm.journal == []  # no device was taken for it


def test_messages_are_in_the_report(farm):
    farm.device("desk")
    farm.run(
        OBSERVER
        + """
def test_it(dut, cec):
    asked = cec.send("give device power status", to=3)
    assert cec.wait_for("report power status", after=asked).data == b"\\x01"
    assert False, "on purpose"
""",
        "--dut-report=out",
    )

    assert farm.cases["it"].outcome == "failed"  # also then the messages are there
    report = (farm.path / "out/report.html").read_text()
    assert "2026-01-01, UTC" in report
    assert "00:00:00.250  tuner 1 &gt; tv: give device vendor id  [30 8c]" in report
    assert "tv (test) &gt; tuner 1: give device power status  [03 8f]" in report
    assert "tuner 1 &gt; tv: report power status  [30 90 01]" in report
    assert "the observer is closed" in report


def test_a_device_can_forbid_it(farm):
    farm.device("desk", forbidden=["cec"])
    farm.run(OBSERVER + "def test_it(dut, cec): cec.send('standby')")

    assert farm.cases["it"].outcome == "failed"
    assert "desk forbids cec" in farm.cases["it"].message
