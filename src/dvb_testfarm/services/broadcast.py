# SPDX-License-Identifier: GPL-2.0-or-later
"""A made-up transponder with a picture, for the service `satip`.

    channels = [Service(101, "News"), Service(102, "Sport")]
    services.start("satip", files={"on_air.ts": broadcast(channels)}, beside=dut)

It is test.ts with tables of our own, so every channel has the same picture and sound.
"""

import heapq
from dataclasses import replace

from ..modules.tables import PACKET, basic, packets
from . import media

VIDEO, AUDIO = 0x100, 0x101  # in test.ts
TABLES = 0x1000  # the pid of the table of the first channel
SECONDS = 9.6  # test.ts


def pid_of(packet):
    return (packet[1] & 0x1F) << 8 | packet[2]


def broadcast(services, tsid=1, onid=1, tuning=b"", now=None):
    """Return a transport stream with these channels, each a `tables.Service` with its events.

    tuning   what satellite(), cable() or terrestrial() of `tables` returns, for the NIT
    now      the time in the stream; without it there is none. The stream is repeated, so
             that time stands still.
    """
    if not services:
        raise ValueError("give at least one channel")
    placed = [
        replace(each, pmt_pid=TABLES + number, video=VIDEO, audio=AUDIO)
        for number, each in enumerate(services)
    ]
    data = media("test.ts").read_bytes()
    old = [data[at : at + PACKET] for at in range(0, len(data), PACKET)]
    tables = basic(tsid, onid, placed, tuning=tuning, now=now)
    due = [(table.first, order, table) for order, table in enumerate(tables)]
    heapq.heapify(due)
    result, waiting, counters = [], [], {}
    for number, packet in enumerate(old):
        while due[0][0] <= number * SECONDS / len(old):
            when, order, table = due[0]
            heapq.heapreplace(due, (when + table.every, order, table))
            for section in table.sections:
                waiting += packets(table.pid, section)
        # The picture and the sound stay where they are. All the rest is room for tables.
        if pid_of(packet) in (VIDEO, AUDIO):
            result.append(packet)
        elif waiting:
            new = bytearray(waiting.pop(0))
            pid = pid_of(new)
            new[3] |= counters.get(pid, 0)
            counters[pid] = counters.get(pid, 0) + 1 & 15
            result.append(bytes(new))
        else:
            result.append(b"\x47\x1f\xff\x10" + b"\xff" * (PACKET - 4))
    if waiting:
        raise ValueError(f"{len(waiting)} packets with tables do not fit; give fewer events")
    return b"".join(result)
