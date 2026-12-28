# SPDX-License-Identifier: GPL-2.0-or-later
"""Make a transport stream with the tables that a search and an EPG read.

    services = [Service(101, "News"), Service(102, "Sport", number=2)]
    tables = basic(tsid=1, onid=0x20FA, services=services)
    stream(tables, seconds=10)      # bytes, for a file or for PretendTuner

Nothing here comes from a broadcast. A table is sent every so many seconds, as in
a real stream; `Table.every` and `Table.first` say when. The numbers and the
layout are those of ETSI EN 300 468 and ISO/IEC 13818-1.
"""

import heapq
import struct
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

PACKET = 188
RATE = 500_000  # bits per second
NIT, SDT, EIT, TDT = 0x10, 0x11, 0x12, 0x14  # their pids; that of the PAT is 0
BAT = SDT
TV, RADIO, HD_TV = 0x01, 0x02, 0x19
LARGEST = 1021  # bytes after the length in a section; an EIT may be longer


def _crc_table():
    for byte in range(256):
        value = byte << 24
        for _ in range(8):
            value = (value << 1 ^ (0x04C11DB7 if value & 0x80000000 else 0)) & 0xFFFFFFFF
        yield value


CRC = tuple(_crc_table())


def crc(data):
    value = 0xFFFFFFFF
    for byte in data:
        value = (value << 8 & 0xFFFFFFFF) ^ CRC[value >> 24 ^ byte]
    return value


@dataclass(frozen=True)
class Table:
    """One or more sections on a pid, sent together every so many seconds."""

    pid: int
    sections: tuple
    every: float
    first: float = 0.0  # when they come for the first time


@dataclass
class Event:
    id: int
    start: datetime  # with a timezone
    minutes: int
    title: str
    text: str = ""
    language: str = "eng"


@dataclass
class Service:
    id: int
    name: str
    provider: str = "dvb-testfarm"
    type: int = TV
    number: int | None = None  # logical channel number
    pmt_pid: int | None = None  # 0x100 and up when it is not given
    video: int | None = None  # pid; without it there is no picture and no sound
    audio: int | None = None
    events: list = field(default_factory=list)


# Building blocks


def descriptor(tag, data):
    if len(data) > 255:
        raise ValueError(f"descriptor 0x{tag:02x} is too long: {len(data)} bytes")
    return bytes((tag, len(data))) + data


def text(value):
    """Encode a text; without a code in front receivers read it as Latin."""
    return value.encode("ascii") if value.isascii() else b"\x15" + value.encode("utf-8")


def with_length(data):
    return struct.pack(">H", 0xF000 | len(data)) + data


def section(table_id, extension, body, number=0, last=0, version=0, private=True):
    """Return one section, with its header and its checksum."""
    length = len(body) + 9
    if length > (4093 if 0x4E <= table_id <= 0x6F else LARGEST):
        raise ValueError(f"section of table 0x{table_id:02x} is too long: {length} bytes")
    data = (
        struct.pack(
            ">BHHBBB",
            table_id,
            (0xF000 if private else 0xB000) | length,
            extension,
            0xC1 | version << 1,
            number,
            last,
        )
        + body
    )
    return data + struct.pack(">I", crc(data))


def in_sections(table_id, extension, head, items, version=0, tail=lambda items: b"".join(items)):
    """Divide items over as many sections as it takes."""
    room = LARGEST - 9 - len(head) - 2
    groups, size = [[]], 0
    for item in items:
        if groups[-1] and size + len(item) > room:
            groups.append([])
            size = 0
        groups[-1].append(item)
        size += len(item)
    return tuple(
        section(table_id, extension, head + tail(group), number, len(groups) - 1, version)
        for number, group in enumerate(groups)
    )


# Tables


def pat(tsid, services, version=0):
    body = struct.pack(">HH", 0, 0xE000 | NIT)
    body += b"".join(struct.pack(">HH", each.id, 0xE000 | each.pmt_pid) for each in services)
    return section(0x00, tsid, body, version=version, private=False)


def pmt(service, version=0):
    streams = [(0x02, service.video), (0x03, service.audio)]
    clock = service.video or service.audio or 0x1FFF
    body = struct.pack(">HH", 0xE000 | clock, 0xF000)
    for kind, pid in streams:
        if pid:
            body += struct.pack(">BHH", kind, 0xE000 | pid, 0xF000)
    return section(0x02, service.id, body, version=version, private=False)


def sdt(tsid, onid, services, other=False, version=0):
    items = []
    for each in services:
        provider, name = text(each.provider), text(each.name)
        about = descriptor(
            0x48, bytes((each.type, len(provider))) + provider + bytes((len(name),)) + name
        )
        flags = 0xFD if each.events else 0xFC  # whether there is an EIT
        items.append(struct.pack(">HBH", each.id, flags, 0x8000 | len(about)) + about)
    head = struct.pack(">HB", onid, 0xFF)
    return in_sections(0x46 if other else 0x42, tsid, head, items, version)


def bcd(value, digits):
    return bytes.fromhex(f"{value:0{digits}d}")


def satellite(frequency, position, polarisation, symbol_rate, s2=True):
    """Describe how to tune; the frequency is in kHz, the position in 0.1 degree east."""
    way = 0x80 | {"h": 0, "v": 1}[polarisation] << 5 | (0x06 if s2 else 0x01)
    return descriptor(
        0x43,
        bcd(frequency // 10, 8)
        + bcd(position, 4)
        + bytes((way,))
        + bcd(symbol_rate // 100 * 10 + 3, 8),  # the last digit is the FEC, 3/4
    )


def cable(frequency, symbol_rate, modulation=3):
    """Describe how to tune; the frequency is in kHz."""
    return descriptor(
        0x44,
        bcd(frequency * 10, 8)
        + b"\xff\xf0"
        + bytes((modulation,))
        + bcd(symbol_rate // 100 * 10, 8),
    )


def terrestrial(frequency):
    """Describe how to tune to DVB-T; the frequency is in kHz."""
    return descriptor(0x5A, struct.pack(">IBBBI", frequency * 100, 0x1F, 0x81, 0x1A, 0xFFFFFFFF))


def numbers(services):
    """Return the logical channel numbers, as many networks send them."""
    data = b"".join(
        struct.pack(">HH", each.id, 0xFC00 | each.number) for each in services if each.number
    )
    return descriptor(0x5F, struct.pack(">I", 0x28)) + descriptor(0x83, data) if data else b""


def nit(network, streams, name="dvb-testfarm", other=False, version=0):
    """`streams` is a list of (tsid, onid, descriptors)."""
    items = [struct.pack(">HH", tsid, onid) + with_length(about) for tsid, onid, about in streams]
    return in_sections(
        0x41 if other else 0x40,
        network,
        with_length(descriptor(0x40, text(name))),
        items,
        version,
        tail=lambda group: with_length(b"".join(group)),
    )


def bat(bouquet, streams, name="dvb-testfarm", version=0):
    """`streams` is a list of (tsid, onid, descriptors)."""
    items = [struct.pack(">HH", tsid, onid) + with_length(about) for tsid, onid, about in streams]
    return in_sections(
        0x4A,
        bouquet,
        with_length(descriptor(0x47, text(name))),
        items,
        version,
        tail=lambda group: with_length(b"".join(group)),
    )


def moment(when):
    when = when.astimezone(UTC)
    day = when.date().toordinal() - datetime(1858, 11, 17).toordinal()
    return struct.pack(">H", day) + bcd(int(when.strftime("%H%M%S")), 6)


def tdt(when):
    return struct.pack(">BH", 0x70, 0x7005) + moment(when)


def describe(event, running=0):
    title, words = text(event.title), text(event.text)
    about = descriptor(
        0x4D,
        event.language.encode() + bytes((len(title),)) + title + bytes((len(words),)) + words,
    )
    hours, minutes = divmod(event.minutes, 60)
    return (
        struct.pack(">H", event.id)
        + moment(event.start)
        + bcd(hours * 10000 + minutes * 100, 6)
        + struct.pack(">H", running << 13 | len(about))
        + about
    )


def eit(tsid, onid, service, version=0):
    """Return now and next, and the schedule of at most eight events of a service."""
    events = sorted(service.events, key=lambda event: event.start)
    result = []
    for number, event in enumerate((events + [None, None])[:2]):
        body = struct.pack(">HHBB", tsid, onid, 1, 0x4E)
        body += describe(event, 1 if number else 4) if event else b""
        result.append(section(0x4E, service.id, body, number, 1, version))
    for number, event in enumerate(events[:8]):
        body = struct.pack(">HHBB", tsid, onid, len(events[:8]) - 1, 0x50) + describe(event)
        result.append(section(0x50, service.id, body, number, len(events[:8]) - 1, version))
    return tuple(result)


def evening(start, *titles, minutes=30):
    """Return events that follow each other."""
    return [
        Event(number, start + timedelta(minutes=minutes * (number - 1)), minutes, title)
        for number, title in enumerate(titles, 1)
    ]


# A whole stream


def basic(tsid, onid, services, tuning=b"", network=None, now=None):
    """Return the tables of one transponder, repeated as often as in a real stream.

    tuning   what satellite(), cable() or terrestrial() returns, for the NIT
    now      the time in the stream; without it there is no time
    """
    placed = [
        each if each.pmt_pid else replace(each, pmt_pid=0x100 + number)
        for number, each in enumerate(services)
    ]
    tables = [
        Table(0, (pat(tsid, placed),), 0.1),
        *(Table(each.pmt_pid, (pmt(each),), 0.1) for each in placed),
        Table(SDT, sdt(tsid, onid, placed), 1),
        Table(NIT, nit(network or onid, [(tsid, onid, tuning + numbers(placed))]), 1),
    ]
    tables += [Table(EIT, eit(tsid, onid, each), 1) for each in placed if each.events]
    if now:
        tables.append(Table(TDT, (tdt(now),), 1))
    return tables


def packets(pid, data):
    """Give the packets of a section, without their counter."""
    data = b"\0" + data
    for at in range(0, len(data), PACKET - 4):
        head = struct.pack(">BHB", 0x47, (0 if at else 0x4000) | pid, 0x10)
        yield head + data[at : at + PACKET - 4].ljust(PACKET - 4, b"\xff")


def stream(tables, seconds, rate=RATE):
    """Return a transport stream of `seconds` with these tables, each at its time.

    It can be repeated without end when `seconds` is a multiple of every `every`.
    """
    total = int(seconds * rate / 8 / PACKET)
    due = [(table.first, order, table) for order, table in enumerate(tables)]
    heapq.heapify(due)
    counters, waiting, result = {}, [], []
    empty = b"\x47\x1f\xff\x10" + b"\xff" * (PACKET - 4)
    for number in range(total):
        now = number * PACKET * 8 / rate
        while due[0][0] <= now:
            when, order, table = due[0]
            heapq.heapreplace(due, (when + table.every, order, table))
            for data in table.sections:
                waiting += packets(table.pid, data)
        if not waiting:
            result.append(empty)
            continue
        packet = bytearray(waiting.pop(0))
        pid = (packet[1] & 0x1F) << 8 | packet[2]
        packet[3] |= counters.get(pid, 0)
        counters[pid] = counters.get(pid, 0) + 1 & 15
        result.append(bytes(packet))
    if waiting:
        raise ValueError(f"{len(waiting)} packets do not fit; use a higher rate than {rate}")
    return b"".join(result)
