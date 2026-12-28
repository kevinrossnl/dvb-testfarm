# SPDX-License-Identifier: GPL-2.0-or-later
"""The tables of a stream are read as they were made."""

import struct

import pytest

from dvb_testfarm import si
from dvb_testfarm.modules import tables

SERVICES = [
    tables.Service(101, "News", number=1),
    tables.Service(102, "Spörtkanaal", type=tables.HD_TV),
]
TUNING = tables.satellite(11493750, 192, "h", 22000000)


def stream(services=SERVICES, tuning=TUNING, seconds=2, **more):
    return tables.stream(tables.basic(7, 9, services, tuning, **more), seconds)


def delivery(descriptor):
    """Return how a NIT with this descriptor says to tune, and what was wrong with it."""
    found = si.from_sections((0x10, each) for each in tables.nit(1, [(7, 9, descriptor)]))
    return found.tables["nit actual 1"]["transports"]["9:7"]["delivery"], found.errors


def test_what_is_in_a_stream():
    found = si.read(stream())

    assert found.tables == {
        "pat 7": {"version": 0, "programs": {"101": 0x100, "102": 0x101}},
        "sdt actual 9:7": {
            "version": 0,
            "services": {
                "101": {"name": "News", "provider": "dvb-testfarm", "type": 1},
                "102": {"name": "Spörtkanaal", "provider": "dvb-testfarm", "type": 0x19},
            },
        },
        "nit actual 9": {
            "version": 0,
            "name": "dvb-testfarm",
            "transports": {
                "9:7": {
                    "delivery": [
                        {
                            "system": "dvb-s",
                            "position": "19.2E",
                            "frequency": 11493750,
                            "polarisation": "h",
                            "symbol_rate": 22000000,
                            "fec": "3/4",
                            "generation": 2,
                            "modulation": "8psk",
                        }
                    ],
                    "services": {},
                    "numbers": {"101": 1},
                }
            },
        },
    }
    assert (found.incomplete, found.damaged, found.errors) == ([], 0, [])
    assert found.own_ids == (9, 7)


def test_twice_the_same():
    data = stream()
    assert si.read(data).as_json() == si.read(data).as_json()


def test_kept_as_json():
    found = si.read(stream())
    assert si.Found.from_json(found.as_json()) == found


def test_from_a_file(tmp_path):
    path = tmp_path / "saved.ts"
    path.write_bytes(stream())
    assert si.read_file(path) == si.read(stream())


def test_a_recording_that_starts_halfway_a_packet():
    data = stream()
    assert si.read(data[100:]).tables == si.read(data).tables


@pytest.mark.parametrize("data", [b"", b"no stream" * 100])
def test_no_stream(data, tmp_path):
    path = tmp_path / "saved.ts"
    path.write_bytes(data)
    with pytest.raises(ValueError, match="not a transport stream"):
        si.read_file(path)


def test_the_other_tables():
    other = tables.sdt(8, 9, SERVICES[:1], other=True)
    bouquet = tables.bat(5, [(7, 9, tables.descriptor(0x41, struct.pack(">HB", 101, 1)))])
    network = tables.nit(2, [(8, 9, b"")], other=True)
    found = si.from_sections(
        [*((0x11, each) for each in other + bouquet), *((0x10, each) for each in network)]
    )
    assert sorted(found.tables) == ["bat 5", "nit other 2", "sdt other 9:8"]
    assert found.tables["bat 5"]["transports"]["9:7"]["services"] == {"101": 1}


def test_a_table_in_many_sections():
    many = [tables.Service(number, f"Channel {number}") for number in range(1, 101)]
    sections = tables.sdt(7, 9, many)
    assert len(sections) > 2

    assert (
        len(si.from_sections((0x11, s) for s in sections).tables["sdt actual 9:7"]["services"])
        == 100
    )
    missing = si.from_sections((0x11, s) for s in sections[:-1])
    assert (missing.tables, missing.incomplete) == ({}, ["sdt actual 9:7"])


def test_a_damaged_section_is_counted():
    good = tables.sdt(7, 9, SERVICES)[0]
    bad = good[:20] + bytes([good[20] ^ 1]) + good[21:]
    found = si.from_sections([(0x11, bad), (0x11, good)])
    assert found.damaged == 1
    assert list(found.tables) == ["sdt actual 9:7"]


def test_a_lost_packet_costs_only_that_section():
    many = [tables.Service(number, f"Channel {number}") for number in range(1, 31)]
    data = stream(many, b"")
    of_the_sdt = [
        at
        for at in range(0, len(data), 188)
        if (data[at + 1] & 0x1F, data[at + 2]) == (0, tables.SDT)
    ]
    lost = data[: of_the_sdt[1]] + data[of_the_sdt[1] + 188 :]

    assert si.read(lost) == si.read(data)
    assert len(si.read(data).tables["sdt actual 9:7"]["services"]) == 30


def test_the_newest_version_counts():
    old, new = (
        tables.sdt(7, 9, [tables.Service(1, name)], version=version)[0]
        for name, version in (("Old", 4), ("New", 5))
    )
    found = si.from_sections([(0x11, old), (0x11, new)]).tables["sdt actual 9:7"]
    assert (found["version"], found["services"]["1"]["name"]) == (5, "New")


def test_a_table_for_later_is_left_out():
    now = tables.sdt(7, 9, SERVICES)[0]
    later = bytearray(now[:-4])
    later[5] &= 0xFE
    later += struct.pack(">I", tables.crc(bytes(later)))
    assert si.from_sections([(0x11, bytes(later))]).tables == {}


def test_only_pids_that_were_asked():
    """Operators also send lists of their own, on a pid of their own."""
    section = tables.nit(3, [(7, 9, TUNING)])[0]
    own = tables.section(0xBC, 3, section[8:-4])
    data = tables.stream([tables.Table(900, (own,), 1)], 2)
    assert si.read(data).tables == {}
    assert list(si.read(data, pids=[900]).tables) == ["fastscan 3"]


# How to tune


def test_west_vertical_and_the_first_generation():
    descriptor = bytearray(tables.satellite(10714000, 8, "v", 22000000, s2=False))
    descriptor[8] &= 0x7F  # west
    assert delivery(bytes(descriptor)) == (
        [
            {
                "system": "dvb-s",
                "position": "0.8W",
                "frequency": 10714000,
                "polarisation": "v",
                "symbol_rate": 22000000,
                "fec": "3/4",
                "generation": 1,
                "modulation": "qpsk",
            }
        ],
        [],
    )


def test_more_than_one_stream_at_a_frequency():
    """The second descriptor gives the scrambling code and the number of the stream."""
    more = tables.descriptor(0x79, bytes([0xC0, 0x01, 0x02, 0x03, 5]))
    (row,), _ = delivery(TUNING + more)
    assert (row["stream"], row["pls"]) == (5, 0x10203)


def test_cable_and_antenna():
    assert delivery(tables.cable(306000, 6900000))[0] == [
        {
            "system": "dvb-c",
            "frequency": 306000,
            "symbol_rate": 6900000,
            "modulation": "64qam",
            "fec": "auto",
        }
    ]
    assert delivery(tables.terrestrial(498000))[0] == [
        {"system": "dvb-t", "frequency": 498000, "bandwidth": 8}
    ]


def test_a_wrong_descriptor_costs_only_itself():
    """Seen in the wild: a position that is no decimal number."""
    wrong = TUNING[:6] + b"\x19\xe2" + TUNING[8:]
    rows, errors = delivery(wrong + TUNING)
    assert [row["position"] for row in rows] == ["19.2E"]
    assert errors == ["nit actual 1: 9:7: descriptor 0x43: not a decimal number: 19e2"]


def test_no_ids_when_the_tables_do_not_agree():
    """Some transponders send the tables of another one."""
    pat = tables.pat(7, [])
    sdt = tables.sdt(8, 9, SERVICES)[0]
    assert si.from_sections([(0, pat), (0x11, sdt)]).own_ids is None
    assert si.from_sections([(0, pat)]).own_ids is None


@pytest.mark.parametrize(
    ("data", "text"),
    [
        (b"Caf\xc2e", "Café"),  # the alphabet without a code in front: the accent goes first
        (b"\x05Caf\xe9", "Café"),
        (b"\x10\x00\x02\xc8as", "Čas"),
        (b"\x15" + "Čas".encode(), "Čas"),
        (b"\x86ABC\x87 News", "ABC News"),  # codes for the start and end of emphasis
        (b"", ""),
    ],
)
def test_texts(data, text):
    assert si.text(data) == text
