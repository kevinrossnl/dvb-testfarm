# SPDX-License-Identifier: GPL-2.0-or-later
"""A broadcast that is made up, with a picture: its channels and its guide are known."""

from datetime import UTC, datetime

import pytest
import ts  # what repeats it in the container

from dvb_testfarm.modules.tables import Service, crc, evening
from dvb_testfarm.services import media
from dvb_testfarm.services.broadcast import broadcast
from dvb_testfarm.si.tables import read

NOW = datetime(2026, 7, 1, 20, 0, tzinfo=UTC)


def services():
    return [
        Service(101, "First", events=evening(NOW, "News", "Weather")),
        Service(102, "Zigö", events=evening(NOW, "A film")),
    ]


@pytest.fixture(scope="module")
def data():
    return broadcast(services(), tsid=7, onid=8)


def packets(data):
    return [data[at : at + 188] for at in range(0, len(data), 188)]


def on(data, pid):
    return b"".join(
        packet[ts.payload_at(packet) :] for packet in packets(data) if ts.pid_of(packet) == pid
    )


def test_the_channels(data):
    found = read(data)
    names = {
        number: each["name"] for number, each in found.tables["sdt actual 8:7"]["services"].items()
    }
    assert {int(number): name for number, name in names.items()} == {101: "First", 102: "Zigö"}
    assert found.errors == [] and found.damaged == 0


def test_the_guide(data):
    guide = on(data, 0x12)
    assert b"News" in guide and b"Weather" in guide and b"A film" in guide


def test_every_channel_has_the_picture(data):
    """The table of a channel says where its picture and its sound are."""
    for number, pid in ((101, 0x1000), (102, 0x1001)):
        table = on(data, pid)
        size = 3 + (int.from_bytes(table[2:4], "big") & 0xFFF)
        table = table[1 : 1 + size]
        assert crc(table) == 0 and int.from_bytes(table[3:5], "big") == number
        assert b"\x02\xe1\x00" in table and b"\x03\xe1\x01" in table  # pids 0x100 and 0x101


def test_the_picture_did_not_change(data):
    before = media("test.ts").read_bytes()
    assert len(data) == len(before)
    for pid in (0x100, 0x101):
        assert on(data, pid) == on(before, pid)
    # A packet of the picture is where it was, or the picture would not run evenly.
    for old, new in zip(packets(before), packets(data), strict=True):
        if ts.pid_of(old) == 0x100:
            assert old == new


def test_it_can_be_repeated(data):
    stream = ts.Stream(data)
    assert 9.5 < stream.length / ts.CLOCK < 9.7


def test_a_guide_that_is_too_large_is_a_mistake():
    """Half a guide would look like a fault of the program under test."""
    many = [
        Service(number, f"Channel {number}", events=evening(NOW, *["x" * 200] * 8))
        for number in range(1, 200)
    ]
    with pytest.raises(ValueError, match="do not fit"):
        broadcast(many)


def test_without_channels_is_a_mistake():
    with pytest.raises(ValueError, match="at least one"):
        broadcast([])
