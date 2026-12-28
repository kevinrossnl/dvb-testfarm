# SPDX-License-Identifier: GPL-2.0-or-later
"""The pretended tuners answer a program as a driver in the kernel does."""

import pytest

from dvb_testfarm.modules import tables

SERVICES = [tables.Service(1, "News"), tables.Service(2, "Sport")]
DATA = tables.stream(tables.basic(7, 9, SERVICES), 2)
SATELLITE = {
    "system": "dvb-s",
    "frequency": 11000000,
    "polarisation": "h",
    "symbol_rate": 22000000,
    "rate": tables.RATE,
}
CABLE = {"system": "dvb-c", "frequency": 306000, "rate": tables.RATE}
LOCK = 0x1F

# 11.0 GHz is in the low band: 1250 MHz above 9750 MHz.
TUNED = """
tuner = device("frontend0")
ioctl(tuner, FE_SET_VOLTAGE, H)
ioctl(tuner, FE_SET_TONE, OFF)
tune(tuner, 6, 1250000)
assert event(tuner) == 0x1F
"""


def test_lock(tuners):
    tuners.on_air((DATA, SATELLITE))

    assert tuners.run(TUNED + "result = status(tuner)") == LOCK


@pytest.mark.parametrize(
    "change",
    [
        "ioctl(tuner, FE_SET_VOLTAGE, V)",
        "ioctl(tuner, FE_SET_TONE, ON)",
        "frequency = 1290000",
        "symbol_rate = 27500000",
    ],
)
def test_no_lock_when_something_differs(tuners, change):
    tuners.on_air((DATA, SATELLITE))

    found = tuners.run(
        f"""
tuner = device("frontend0")
ioctl(tuner, FE_SET_VOLTAGE, H)
ioctl(tuner, FE_SET_TONE, OFF)
frequency, symbol_rate = 1250000, 22000000
{change}
tune(tuner, 6, frequency, symbol_rate)
result = [event(tuner, 1), status(tuner)]
"""
    )

    assert found == [None, 0]


STRICT = """
tuner = device("frontend0")
ioctl(tuner, FE_SET_VOLTAGE, H)
ioctl(tuner, FE_SET_TONE, OFF)
result = []
for more in {wanted!r}:
    tune(tuner, 6, 1250000, more=more)
    result.append(event(tuner, 1) == 0x1F)
"""


def test_strict(tuners):
    exact = [[4, [9]], [9, [3, 9]], [42, [5]]]
    tuners.on_air((DATA, {**SATELLITE, "exactly": exact}))
    right = [(4, 9), (9, 3), (42, 5)]

    found = tuners.run(
        STRICT.format(
            wanted=[
                right,
                [(4, 9), (9, 9), (42, 5)],  # the tuner looks for the FEC itself
                [(4, 0), *right[1:]],
                [(4, 9), (9, 4), (42, 5)],
                [(4, 9), (9, 3), (42, 6)],
                right[:2],
                right,
            ]
        )
    )

    assert found == [True, True, False, False, False, False, True]


def test_what_was_asked(tuners):
    tuners.on_air((DATA, CABLE))
    tuners.run('tuner = device("frontend1"); tune(tuner, 1, 306000000, 6900000)')

    assert tuners.ask(asked=True)["asked"] == [
        {
            "tuner": 1,
            "tune": {
                "system": "dvb-c",
                "frequency": 306000,
                "polarisation": None,
                "symbol_rate": 6900000,
            },
            "properties": {"17": 1, "3": 306000000, "8": 6900000},
        }
    ]


def test_filter_gives_whole_sections(tuners):
    tuners.on_air((DATA, SATELLITE))

    found = tuners.run(
        TUNED
        + """
demux = filtered(0x11, bytes([0x42]), bytes([0xFF]))
result = [read(demux).hex() for _ in range(3)]
"""
    )

    assert found == [tables.sdt(7, 9, SERVICES)[0].hex()] * 3


def test_filter_on_a_number_after_the_length(tuners):
    """The two bytes with the length do not count in a filter."""
    tuners.on_air((DATA, SATELLITE))

    found = tuners.run(
        TUNED
        + """
right = filtered(0x11, bytes([0x42, 0, 7]), bytes([0xFF, 0xFF, 0xFF]))
wrong = filtered(0x11, bytes([0x42, 0, 8]), bytes([0xFF, 0xFF, 0xFF]))
result = [len(read(right)), read(wrong, 3)]
"""
    )

    assert found == [len(tables.sdt(7, 9, SERVICES)[0]), None]


def test_filter_for_everything_but_this_version(tuners):
    tuners.on_air((DATA, SATELLITE))

    found = tuners.run(
        TUNED
        + """
def version(number):
    # Bits 1 to 5 of byte 5; `mode` says that at least one of them must differ.
    value, mask = bytes([0x42, 0, 0, number << 1]), bytes([0xFF, 0, 0, 0x3E])
    return filtered(0x11, value, mask, bytes([0, 0, 0, 0x3E]))

result = [read(version(0), 3), len(read(version(1)))]
"""
    )

    assert found == [None, len(tables.sdt(7, 9, SERVICES)[0])]


def test_signal_that_goes_and_comes_back(tuners):
    tuners.on_air((DATA, SATELLITE))
    program = tuners.start(
        TUNED
        + """
demux = filtered(0x10, bytes([0x40]), bytes([0xFF]))
assert read(demux)
print("locked", flush=True)
lost = [event(tuner), status(tuner)]
while read(demux, 0):
    pass
lost.append(read(demux, 3))
print("lost", flush=True)
result = [lost, event(tuner), len(read(demux))]
"""
    )
    assert program.stdout.readline() == "locked\n"
    tuners.ask(signal=False, tuner=0)
    assert program.stdout.readline() == "lost\n"
    tuners.ask(signal=True, tuner=0)

    output, errors = program.communicate(timeout=60)

    assert not errors
    size = len(tables.nit(9, [(7, 9, b"")])[0])
    assert output.strip() == f"[[0, 0, null], {LOCK}, {size}]"


def test_nothing_without_a_lock(tuners):
    tuners.on_air((DATA, SATELLITE))

    assert tuners.run("result = read(filtered(0, bytes(1), bytes(1)), 1)") is None


def test_stream_with_the_chosen_pids(tuners):
    tuners.on_air((DATA, SATELLITE))

    found = tuners.run(
        TUNED
        + """
demux = device("demux0")
ioctl(demux, DMX_SET_PES_FILTER, struct.pack("<H2x4I", 0x10, 0, 3, 20, 4))
ioctl(demux, DMX_ADD_PID, struct.pack("<H", 0x11))
data = b""
end = time.monotonic() + 10
while len(data) < 188 * 6 and time.monotonic() < end:
    data += read(demux, 5, 65536)
result = data.hex()
"""
    )

    data = bytes.fromhex(found)
    chosen = [
        DATA[at : at + 188]
        for at in range(0, len(DATA), 188)
        if (DATA[at + 1] & 0x1F) << 8 | DATA[at + 2] in (0x10, 0x11)
    ]
    first = chosen.index(data[:188])
    assert [data[at : at + 188] for at in range(0, len(data), 188)] == (
        (chosen * 9)[first : first + len(data) // 188]
    )


def test_unknown_device(tuners):
    found = tuners.run(
        """
try:
    device("demux9")
except OSError as error:
    result = error.errno
"""
    )

    assert found == 19  # ENODEV


def test_not_a_stream(tuners):
    answer = tuners.on_air((b"something else", SATELLITE))

    assert "not a transport stream" in answer["error"]


def test_section_over_more_packets(sections_in):
    services = [tables.Service(number, "A long name" * 5) for number in range(1, 13)]
    wanted = tables.sdt(1, 2, services)
    data = tables.stream([tables.Table(0x11, wanted, 1)], 1)

    assert max(map(len, wanted)) > 4 * 188
    assert tuple(section for _, _, section in sections_in(data)) == wanted


def test_sections_directly_after_each_other(sections_in):
    """Real streams do this; ours starts every section in a packet of its own."""
    first, second = (tables.section(0x42, number, bytes(100)) for number in (1, 2))
    both = first + second
    data = b"\x47\x40\x11\x10\0" + both[:183]
    rest = both[183:]
    # A new section begins in the second packet as well, after `rest`.
    third = tables.section(0x42, 3, b"")
    data += b"\x47\x40\x11\x11" + bytes((len(rest),)) + (rest + third).ljust(183, b"\xff")

    assert [section for _, _, section in sections_in(data)] == [first, second, third]
