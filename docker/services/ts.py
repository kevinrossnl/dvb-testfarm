# SPDX-License-Identifier: GPL-2.0-or-later
"""Repeat a transport stream without end and without a gap, at its own speed."""

SIZE = 188
CLOCK = 90000
WRAP = 1 << 33


def pid_of(packet):
    return (packet[1] & 0x1F) << 8 | packet[2]


def payload_at(packet):
    """Return where the payload of a packet starts; its size when there is none."""
    if not packet[3] & 0x10:
        return SIZE
    return 5 + packet[4] if packet[3] & 0x20 else 4


def pcr_of(packet):
    """Return the clock in a packet, in ticks of 90 kHz."""
    if packet[3] & 0x20 and packet[4] >= 7 and packet[5] & 0x10:
        return int.from_bytes(packet[6:11], "big") >> 7
    return None


def stamps_of(packet):
    """Return where the PTS and the DTS in a packet are."""
    at = payload_at(packet)
    if not packet[1] & 0x40 or at + 19 > SIZE or packet[at : at + 3] != b"\0\0\1":
        return []
    if not (0xC0 <= packet[at + 3] <= 0xEF or packet[at + 3] == 0xBD):
        return []
    return [at + 9, at + 14][: {0x80: 1, 0xC0: 2}.get(packet[at + 7] & 0xC0, 0)]


def read_stamp(packet, at):
    a, b, c, d, e = packet[at : at + 5]
    return (a & 0x0E) << 29 | b << 22 | (c & 0xFE) << 14 | d << 7 | e >> 1


def write_stamp(packet, at, value):
    packet[at] = packet[at] & 0xF1 | value >> 29 & 0x0E
    packet[at + 1] = value >> 22 & 0xFF
    packet[at + 2] = value >> 14 & 0xFE | 1
    packet[at + 3] = value >> 7 & 0xFF
    packet[at + 4] = value << 1 & 0xFE | 1


class Stream:
    """A file with one programme. Its length must be a whole number of pictures."""

    def __init__(self, data):
        if (
            not data
            or len(data) % SIZE
            or any(data[at] != 0x47 for at in range(0, len(data), SIZE))
        ):
            raise ValueError("not a transport stream of whole packets of 188 bytes")
        self.packets = [data[at : at + SIZE] for at in range(0, len(data), SIZE)]
        clocks = [
            (index, pid_of(packet), pcr_of(packet))
            for index, packet in enumerate(self.packets)
            if pcr_of(packet) is not None
        ]
        if len(clocks) < 2:
            raise ValueError("a transport stream without a clock (PCR)")
        pid = clocks[0][1]
        self.clocks = [(index, clock) for index, of, clock in clocks if of == pid]
        times = sorted(
            read_stamp(packet, stamps_of(packet)[0])
            for packet in self.packets
            if pid_of(packet) == pid and stamps_of(packet)
        )
        if len(times) < 2:
            raise ValueError("the pictures in this transport stream have no time")
        # From the first picture to the end of the last one.
        self.length = (
            times[-1]
            - times[0]
            + min(b - a for a, b in zip(times, times[1:], strict=False) if b > a)
        )

    def parts(self):
        """Give (seconds since the start, packets) for ever. Send each part at its time."""
        first = self.clocks[0][1]
        starts = [0, *(index for index, _ in self.clocks[1:]), len(self.packets)]
        counters = {}
        shift = 0
        while True:
            for (_, clock), start, end in zip(self.clocks, starts, starts[1:], strict=False):
                packets = [
                    self._again(packet, shift, counters) for packet in self.packets[start:end]
                ]
                yield (clock - first + shift) / CLOCK, packets
            shift += self.length

    def _again(self, packet, shift, counters):
        """Return a packet as it is after `shift` ticks of the clock."""
        packet = bytearray(packet)
        pid = pid_of(packet)
        if packet[3] & 0x10:
            counters[pid] = (counters.get(pid, packet[3] - 1 & 15) + 1) & 15
        if pid != 0x1FFF:
            packet[3] = packet[3] & 0xF0 | counters.get(pid, packet[3] & 15)
        if (clock := pcr_of(packet)) is not None:
            rest = int.from_bytes(packet[6:12], "big") & 0x7FFF
            packet[6:12] = (((clock + shift) % WRAP) << 15 | rest).to_bytes(6, "big")
        for at in stamps_of(packet):
            write_stamp(packet, at, (read_stamp(packet, at) + shift) % WRAP)
        return bytes(packet)
