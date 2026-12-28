# SPDX-License-Identifier: GPL-2.0-or-later
"""From the packets of a transport stream, or from sections, to what the tables say."""

import json
import mmap
import re
import unicodedata
from dataclasses import asdict, dataclass, field

from ..modules.tables import BAT, NIT, PACKET, crc

PAT = 0
PIDS = (PAT, NIT, BAT)  # the SDT has the pid of the BAT
PAT_TABLE, SDT_ACTUAL, SDT_OTHER = 0x00, 0x42, 0x46
# Tables with the layout of a NIT. The last one is a list that some operators send for a quick
# search, on a pid of their own.
NETWORKS = {0x40: "nit actual", 0x41: "nit other", 0x4A: "bat", 0xBC: "fastscan"}

POLARISATIONS = "hvlr"
SATELLITE_MODULATIONS = {0: "auto", 1: "qpsk", 2: "8psk", 3: "16qam"}
CABLE_MODULATIONS = {1: "16qam", 2: "32qam", 3: "64qam", 4: "128qam", 5: "256qam"}
FECS = {
    **{1: "1/2", 2: "2/3", 3: "3/4", 4: "5/6", 5: "7/8", 6: "8/9", 7: "3/5", 8: "4/5"},
    9: "9/10",
}
BANDWIDTHS = {0: 8, 1: 7, 2: 6, 3: 5}  # MHz

# In the alphabet without a code in front (ISO/IEC 6937) an accent goes before its letter.
ACCENTS = {
    **{0xC1: "\u0300", 0xC2: "\u0301", 0xC3: "\u0302", 0xC4: "\u0303", 0xC5: "\u0304"},
    **{0xC6: "\u0306", 0xC7: "\u0307", 0xC8: "\u0308", 0xCA: "\u030a", 0xCB: "\u0327"},
    **{0xCD: "\u030b", 0xCE: "\u0328", 0xCF: "\u030c"},
}
LETTERS = dict(
    zip(
        b"\xa4\xa8\xe1\xe2\xe6\xe8\xe9\xea\xec\xf1\xf2\xf3\xf5\xf6\xf8\xf9\xfa\xfb\xfc\xfd",
        "€¤ÆĐĲŁØŒÞæđðıĳłøœßþŧ",
        strict=True,
    )
)


@dataclass
class Found:
    """What the tables say. All of it is plain, so it can be kept as JSON."""

    tables: dict = field(default_factory=dict)  # by name, such as "sdt actual 9:7"
    incomplete: list = field(default_factory=list)  # tables of which a part was missed
    damaged: int = 0  # sections with a wrong checksum or length
    errors: list = field(default_factory=list)  # what is sent, but cannot be right

    def as_json(self):
        return json.dumps(asdict(self), indent=1, sort_keys=True, ensure_ascii=False) + "\n"

    @classmethod
    def from_json(cls, source):
        return cls(**json.loads(source))

    @property
    def own_ids(self):
        """(network, transport) of the transponder that this came from.

        None when a table is missing, or when they do not agree: some transponders send the
        tables of another one.
        """
        pats = [name.split()[-1] for name in self.tables if name.startswith("pat ")]
        sdts = [name.split()[-1] for name in self.tables if name.startswith("sdt actual ")]
        if len(pats) != 1 or len(sdts) != 1:
            return None
        network, transport = sdts[0].split(":")
        return (int(network), int(transport)) if transport == pats[0] else None

    def satellite(self, position):
        """Return the transponders that the tables name for a satellite, such as 19.2E."""
        rows = {}
        for table in self.tables.values():
            for transport in table.get("transports", {}).values():
                for row in transport["delivery"]:
                    if row.get("position") == position:
                        rows[json.dumps(row, sort_keys=True)] = row
        return sorted(rows.values(), key=lambda row: (row["frequency"], json.dumps(row)))


def position_name(tenths):
    """Return the name of a position in 0.1 degree east: 192 is 19.2E, -8 and 3592 are 0.8W."""
    if not -1800 <= tenths < 3600:
        raise ValueError(f"position {tenths} is not between -1800 and 3600")
    if tenths > 1800:
        tenths -= 3600
    return f"{abs(tenths) // 10}.{abs(tenths) % 10}{'W' if tenths < 0 else 'E'}"


# Sections


def start_of_packets(data):
    """Return where the first whole packet begins; a recording can start halfway one."""
    for start in range(min(PACKET, len(data))):
        marks = data[start : start + 20 * PACKET : PACKET]
        whole = (len(data) - start) // PACKET
        if whole and marks[: min(whole, 20)] == b"\x47" * min(whole, 20):
            return start
    raise ValueError("not a transport stream with packets of 188 bytes")


def sections_in(data, pids=PIDS):
    """Give (pid, section) for every whole section on these pids."""
    wanted, unfinished, counters = set(pids), {}, {}
    for at in range(start_of_packets(data), len(data) - PACKET + 1, PACKET):
        pid = (data[at + 1] & 0x1F) << 8 | data[at + 2]
        if pid not in wanted or data[at] != 0x47:
            continue
        packet = data[at : at + PACKET]
        if not packet[3] & 0x10:  # nothing in it
            continue
        counter, before = packet[3] & 0x0F, counters.get(pid)
        if counter == before:  # sent twice
            continue
        counters[pid] = counter
        if packet[1] & 0x80 or (before is not None and counter != before + 1 & 0x0F):
            unfinished.pop(pid, None)  # damaged, or one was lost
            if packet[1] & 0x80:
                continue
        payload = packet[5 + packet[4] if packet[3] & 0x20 else 4 :]
        if packet[1] & 0x40 and payload:  # here a section begins
            end, payload = payload[1 : 1 + payload[0]], payload[1 + payload[0] :]
            if pid in unfinished:
                for section in cut(unfinished.pop(pid) + end)[0]:
                    yield pid, section
            unfinished[pid] = b""
        if pid in unfinished:
            whole, unfinished[pid] = cut(unfinished[pid] + payload)
            for section in whole:
                yield pid, section


def cut(data):
    """Return the whole sections, and what is left."""
    whole = []
    while len(data) >= 3 and data[0] != 0xFF:
        length = 3 + ((data[1] & 0x0F) << 8 | data[2])
        if len(data) < length:
            return whole, data
        whole.append(data[:length])
        data = data[length:]
    return whole, b"" if data[:1] == b"\xff" else data


def read(data, pids=()):
    """Return what the tables in a transport stream say.

    pids    where an operator sends a list of its own, next to the usual places
    """
    return from_sections(sections_in(data, (*PIDS, *pids)))


def read_file(path, pids=()):
    with open(path, "rb") as file:
        try:
            data = mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ)
        except ValueError:  # an empty file
            return read(b"", pids)
        with data:
            return read(data, pids)


def from_sections(sections):
    """Return what sections say, given as (pid, section), in any order."""
    found, seen = Found(), {}
    for _pid, data in sections:
        section = bytes(data)
        if len(section) < 3 or (section[0] != PAT_TABLE and section[0] not in PARSERS):
            continue
        if (
            len(section) < 12
            or len(section) != 3 + ((section[1] & 0x0F) << 8 | section[2])
            or crc(section)
        ):
            found.damaged += 1
        elif section[5] & 1:  # it counts now, not later
            version, number, last = section[5] >> 1 & 0x1F, section[6], section[7]
            versions = seen.setdefault(name_of(section), {})
            # As the last one, so that the newest version is at the end.
            parts = versions.pop((version, last), {})
            versions[version, last] = parts
            parts.setdefault(number, section)
    for name, versions in sorted(seen.items()):
        whole = [
            (version, parts)
            for (version, last), parts in versions.items()
            if all(number in parts for number in range(last + 1))
        ]
        if not whole:
            found.incomplete.append(name)
            continue
        version, parts = whole[-1]
        table, errors = {"version": version}, []
        for number in sorted(parts):
            PARSERS[parts[number][0]](parts[number], table, errors)
        found.tables[name] = table
        found.errors += [f"{name}: {error}" for error in errors]
    return found


def name_of(section):
    id = section[3] << 8 | section[4]
    if section[0] in NETWORKS:
        return f"{NETWORKS[section[0]]} {id}"
    if section[0] == PAT_TABLE:
        return f"pat {id}"
    kind = "actual" if section[0] == SDT_ACTUAL else "other"
    return f"sdt {kind} {section[8] << 8 | section[9]}:{id}"


# What is in a section


def loop(data, head):
    """Give (what comes first, the rest) of items that end with the length of their rest."""
    at = 0
    while at + head <= len(data):
        end = at + head + ((data[at + head - 2] & 0x0F) << 8 | data[at + head - 1])
        yield data[at : at + head], data[at + head : end]
        at = end


def descriptors(data):
    at = 0
    while at + 2 <= len(data) and at + 2 + data[at + 1] <= len(data):
        yield data[at], data[at + 2 : at + 2 + data[at + 1]]
        at += 2 + data[at + 1]


def programs(section, table, errors):
    listed = table.setdefault("programs", {})
    body = section[8:-4]
    for at in range(0, len(body) - 3, 4):
        id = body[at] << 8 | body[at + 1]
        if id:  # 0 is where the NIT is
            listed[str(id)] = (body[at + 2] & 0x1F) << 8 | body[at + 3]


def services(section, table, errors):
    listed = table.setdefault("services", {})
    for head, rest in loop(section[11:-4], 5):
        service = listed[str(head[0] << 8 | head[1])] = {"name": "", "provider": "", "type": None}
        for tag, data in descriptors(rest):
            if tag == 0x48 and len(data) >= 3 and len(data) >= 3 + data[1]:
                name = data[3 + data[1] : 3 + data[1] + data[2 + data[1]]]
                service["type"] = data[0]
                service["provider"], service["name"] = text(data[2 : 2 + data[1]]), text(name)


def network(section, table, errors):
    end = 10 + ((section[8] & 0x0F) << 8 | section[9])
    name = [text(data) for tag, data in descriptors(section[10:end]) if tag in (0x40, 0x47)]
    table["name"] = table.get("name") or "".join(name[:1])
    listed = table.setdefault("transports", {})
    for head, rest in loop(section[end + 2 : -4], 6):
        ids = f"{head[2] << 8 | head[3]}:{head[0] << 8 | head[1]}"
        about = listed.setdefault(ids, {"delivery": [], "services": {}, "numbers": {}})
        stream = {}
        for tag, data in descriptors(rest):
            try:
                if tag in DELIVERIES:
                    about["delivery"].append(DELIVERIES[tag](data))
                elif tag == 0x79:
                    stream = multistream(data)
                elif tag == 0x41:
                    for at in range(0, len(data) - 2, 3):
                        about["services"][str(data[at] << 8 | data[at + 1])] = data[at + 2]
                elif tag == 0x83:
                    for at in range(0, len(data) - 3, 4):
                        number = (data[at + 2] & 0x03) << 8 | data[at + 3]
                        about["numbers"][str(data[at] << 8 | data[at + 1])] = number
            except (ValueError, IndexError) as error:
                errors.append(f"{ids}: descriptor 0x{tag:02x}: {error}")
        for row in about["delivery"]:
            if row["system"] == "dvb-s":
                row.update(stream)


PARSERS = {
    PAT_TABLE: programs,
    SDT_ACTUAL: services,
    SDT_OTHER: services,
    **dict.fromkeys(NETWORKS, network),
}


def decimal(digits):
    """Read a number of which every half byte is a digit."""
    if not re.fullmatch(r"[0-9]+", digits):
        raise ValueError(f"not a decimal number: {digits}")
    return int(digits)


def check_length(data, length):
    if len(data) != length:
        raise ValueError(f"{len(data)} bytes instead of {length}")


def satellite(data):
    check_length(data, 11)
    flags = data[6]
    second = bool(flags & 0x04)
    position = decimal(data[4:6].hex())
    return {
        "system": "dvb-s",
        "position": position_name(position if flags & 0x80 else -position),
        "frequency": decimal(data[:4].hex()) * 10,
        "polarisation": POLARISATIONS[flags >> 5 & 3],
        "symbol_rate": decimal(data[7:].hex()[:7]) * 100,
        "fec": FECS.get(data[10] & 0x0F, "auto"),
        "generation": 2 if second else 1,
        "modulation": SATELLITE_MODULATIONS[flags & 3],
    }


def multistream(data):
    """Return the number of the stream and its scrambling code, as far as they are given."""
    result, at = {}, 1
    if data[0] & 0x80:
        result["pls"] = (data[1] & 0x03) << 16 | data[2] << 8 | data[3]
        at = 4
    if data[0] & 0x40:
        result["stream"] = data[at]
    return result


def cable(data):
    check_length(data, 11)
    return {
        "system": "dvb-c",
        "frequency": round(decimal(data[:4].hex()) / 10),
        "symbol_rate": decimal(data[7:].hex()[:7]) * 100,
        "modulation": CABLE_MODULATIONS.get(data[6], "auto"),
        "fec": FECS.get(data[10] & 0x0F, "auto"),
    }


def terrestrial(data):
    check_length(data, 11)
    bandwidth = data[4] >> 5
    if bandwidth not in BANDWIDTHS:
        raise ValueError(f"unknown bandwidth: {bandwidth}")
    frequency = int.from_bytes(data[:4], "big") // 100
    return {"system": "dvb-t", "frequency": frequency, "bandwidth": BANDWIDTHS[bandwidth]}


DELIVERIES = {0x43: satellite, 0x44: cable, 0x5A: terrestrial}


def text(data):
    """Return a text without the codes for its alphabet and for emphasis."""
    data = bytes(data)
    if data[:1] == b"\x15":
        words = data[1:].decode("utf-8", "replace")
    elif data[:1] == b"\x10" and len(data) >= 3:
        words = in_alphabet(data[3:], data[2])
    elif data[:1] and data[0] <= 0x0B:
        words = in_alphabet(data[1:], data[0] + 4)
    else:
        words = plain(data[1:] if data[:1] and data[0] < 0x20 else data)
    return "".join(each for each in words if unicodedata.category(each) != "Cc").strip()


def in_alphabet(data, number):
    try:
        return data.decode(f"iso8859-{number}", "replace")
    except LookupError:
        return data.decode("latin-1")


def plain(data):
    words, accent = "", ""
    for byte in data:
        if byte in ACCENTS:
            accent = ACCENTS[byte]
            continue
        words += LETTERS.get(byte, chr(byte)) + accent
        accent = ""
    return unicodedata.normalize("NFC", words)
