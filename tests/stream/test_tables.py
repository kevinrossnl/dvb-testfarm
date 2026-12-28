# SPDX-License-Identifier: GPL-2.0-or-later
"""The stream that we make ourselves has the tables it should have, at their times."""

from datetime import UTC, datetime

import pytest

from dvb_testfarm.modules import tables
from dvb_testfarm.modules.stream import rate_of
from dvb_testfarm.services import media

START = datetime(2026, 1, 2, 20, 15, tzinfo=UTC)


def test_checksum():
    assert tables.crc(b"123456789") == 0x0376E6E7  # the check value of CRC-32/MPEG-2


def test_checksum_and_length_of_a_section():
    data = tables.section(0x42, 1, b"abc")

    assert tables.crc(data) == 0
    assert (data[1] & 0x0F) << 8 | data[2] == len(data) - 3


def test_many_services_take_more_sections():
    services = [tables.Service(number, f"Channel {number}") for number in range(1, 101)]

    found = tables.sdt(1, 2, services)

    assert len(found) > 1
    assert [data[6] for data in found] == list(range(len(found)))
    assert {data[7] for data in found} == {len(found) - 1}
    assert all(tables.crc(data) == 0 and len(data) <= 1024 for data in found)
    together = b"".join(found)
    assert all(f"Channel {number}".encode() in together for number in (1, 50, 100))


def test_section_that_is_too_long():
    with pytest.raises(ValueError, match="too long"):
        tables.section(0x42, 1, bytes(1020))


def test_time():
    # The example of EN 300 468, annex C: 13 October 1993, 12:45.
    assert tables.moment(datetime(1993, 10, 13, 12, 45, tzinfo=UTC)).hex() == "c079124500"


def test_events_follow_each_other():
    first, second = tables.evening(START, "One", "Two", minutes=45)

    assert (second.start - first.start).total_seconds() == 45 * 60


def test_every_table_at_its_time(sections_in):
    often = tables.Table(0x10, (tables.section(0x40, 1, b"often"),), 1)
    once = tables.Table(0x11, (tables.section(0x46, 1, b"once"),), 10, first=9.5)

    data = tables.stream([often, once], seconds=10)

    step = 188 * 8 / tables.RATE
    times = [(number * step, pid) for number, pid, _ in sections_in(data)]
    assert [when for when, pid in times if pid == 0x10] == pytest.approx(range(10), abs=0.05)
    assert [when for when, pid in times if pid == 0x11] == pytest.approx([9.5], abs=0.05)


def test_too_much_for_the_rate():
    table = tables.Table(0x10, (tables.section(0x40, 1, bytes(1000)),), 0.01)

    with pytest.raises(ValueError, match="higher rate"):
        tables.stream([table], seconds=1, rate=100_000)


def test_the_same_every_time():
    def make():
        services = [tables.Service(1, "News", events=tables.evening(START, "One"))]
        return tables.stream(tables.basic(1, 2, services, now=START), 2)

    assert make() == make()


def test_rate_of_a_stream():
    assert rate_of(media("test.ts").read_bytes()) == pytest.approx(1_000_000, rel=0.001)


def test_rate_without_a_clock():
    with pytest.raises(ValueError, match="without a clock"):
        rate_of(tables.stream(tables.basic(1, 2, [tables.Service(1, "News")]), 1))
