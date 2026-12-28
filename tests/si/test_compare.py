# SPDX-License-Identifier: GPL-2.0-or-later
"""What differs between two times of reading, and between what is sent and a list."""

import json

import pytest

from dvb_testfarm import si
from dvb_testfarm.modules import tables

TUNING = tables.satellite(11493750, 192, "h", 22000000)
NEWS, SPORT = tables.Service(101, "News"), tables.Service(102, "Sport")

LIST = b"""<?xml version="1.0"?>
<satellites>
  <sat name="Example" flags="0" position="192">
    <transponder frequency="11494000" symbol_rate="22000000" polarization="0" fec_inner="3"
      system="1" modulation="2"/>
    <transponder frequency="12000000" symbol_rate="27500000" polarization="1" fec_inner="0"/>
    <transponder frequency="12100000" symbol_rate="27500000" polarization="1" fec_inner="3"
      system="1" modulation="2" is_id="5" pls_code="1" pls_mode="1"/>
  </sat>
  <sat name="West" position="-8"/>
</satellites>
"""


def found(*services, tuning=TUNING, version=0):
    return si.from_sections(
        [
            *((0x11, each) for each in tables.sdt(7, 9, services, version=version)),
            *((0x10, each) for each in tables.nit(9, [(7, 9, tuning)], version=version)),
        ]
    )


def test_nothing_differs():
    assert si.compare(found(NEWS), found(NEWS)) == []


def test_a_new_version_is_no_difference_by_itself():
    assert si.compare(found(NEWS), found(NEWS, version=3)) == []


def test_what_differs_is_named():
    other = found(tables.Service(101, "News 24"), SPORT)
    assert [str(each) for each in si.compare(found(NEWS), other)] == [
        "sdt actual 9:7: services 101 name: 'News' -> 'News 24'",
        "sdt actual 9:7: services 102: nothing -> "
        "{'name': 'Sport', 'provider': 'dvb-testfarm', 'type': 1}",
    ]


def test_a_table_that_is_not_there():
    only_nit = si.from_sections((0x10, each) for each in tables.nit(9, [(7, 9, TUNING)]))
    assert [str(each) for each in si.compare(found(NEWS), only_nit)] == [
        "sdt actual 9:7: there -> nothing"
    ]


def test_a_table_of_which_a_part_was_missed_is_not_called_gone():
    many = [tables.Service(number, f"Channel {number}") for number in range(1, 101)]
    part = si.from_sections((0x11, each) for each in tables.sdt(7, 9, many)[1:])
    whole = si.from_sections((0x11, each) for each in tables.sdt(7, 9, many))
    assert [str(each) for each in si.compare(whole, part)] == [
        "sdt actual 9:7: there -> not received completely"
    ]


# With a list of transponders


def test_read_a_list():
    listed = si.read_list(LIST)
    assert list(listed) == ["19.2E", "0.8W"]
    first, second, third = listed["19.2E"]
    assert first == {
        "system": "dvb-s",
        "position": "19.2E",
        "frequency": 11494000,
        "polarisation": "h",
        "symbol_rate": 22000000,
        "fec": "3/4",
        "generation": 2,
        "modulation": "8psk",
    }
    assert (second["generation"], second["fec"], second["modulation"]) == (1, "auto", "auto")
    assert (third["stream"], third["pls"]) == (5, 1)


def test_west_can_also_be_counted_on_from_the_east():
    """enigma2 itself does that, and so do some lists."""
    source = b'<satellites><sat position="1801"/><sat position="3592"/></satellites>'
    assert list(si.read_list(source)) == ["179.9W", "0.8W"]


def test_a_position_in_the_list_that_is_no_position():
    with pytest.raises(ValueError, match="position 3601"):
        si.read_list(b'<satellites><sat position="3601"/></satellites>')


def test_what_is_sent_for_a_satellite():
    assert [row["frequency"] for row in found(NEWS).satellite("19.2E")] == [11493750]
    assert found(NEWS).satellite("28.2E") == []


def test_the_same_carrier():
    """A list rounds the frequency, and `auto` fits everything."""
    result = si.with_list(si.read_list(LIST)["19.2E"], found(NEWS).satellite("19.2E"))
    assert result.same == 1
    assert (result.different, result.only_sent) == ([], [])
    assert [row["frequency"] for row in result.only_listed] == [12000000, 12100000]


def test_other_parameters():
    sent = [dict(si.read_list(LIST)["19.2E"][0], fec="2/3", symbol_rate=22000100)]
    ((listed, _, fields),) = si.with_list(si.read_list(LIST)["19.2E"], sent).different
    assert (listed["frequency"], fields) == (11494000, ["fec"])


@pytest.mark.parametrize(
    "change", [{"polarisation": "v"}, {"frequency": 11497000}, {"symbol_rate": 5000000}]
)
def test_another_carrier(change):
    listed = si.read_list(LIST)["19.2E"][:1]
    result = si.with_list(listed, [dict(listed[0], **change)])
    assert (result.same, len(result.only_sent), len(result.only_listed)) == (0, 1, 1)


def test_two_streams_at_one_frequency_are_two_transponders():
    listed = si.read_list(LIST)["19.2E"][2]
    result = si.with_list([listed, dict(listed, stream=6)], [dict(listed, stream=6)])
    assert (result.same, [row["stream"] for row in result.only_listed]) == (1, [5])


def test_a_narrow_neighbour_is_another_carrier():
    """With a low symbol rate there is room for another carrier within 2 MHz."""
    listed = dict(si.read_list(LIST)["19.2E"][0], symbol_rate=1000000)
    result = si.with_list([listed], [dict(listed, frequency=listed["frequency"] + 1500)])
    assert result.same == 0


# On the command line


@pytest.fixture
def files(tmp_path):
    def stream(name, *services):
        path = tmp_path / name
        path.write_bytes(tables.stream(tables.basic(7, 9, list(services), TUNING), 2))
        return str(path)

    stream("one.ts", NEWS)
    stream("two.ts", SPORT)
    (tmp_path / "list.xml").write_bytes(LIST)
    return lambda name: str(tmp_path / name)


def run(*words):
    from dvb_testfarm.si.__main__ import main

    return main(list(words))


def test_command_read(files, capsys, tmp_path):
    assert run("read", files("one.ts")) == 0
    printed = capsys.readouterr().out
    assert json.loads(printed)["tables"] == si.read_file(files("one.ts")).tables

    (tmp_path / "one.json").write_text(printed)
    assert run("compare", files("one.json"), files("one.ts")) == 0
    assert capsys.readouterr().out == "no differences\n"


def test_command_compare(files, capsys):
    assert run("compare", files("one.ts"), files("two.ts")) == 1
    assert "services 101: {" in capsys.readouterr().out


def test_command_list(files, capsys):
    assert run("list", files("list.xml"), "19.2E", files("one.ts")) == 1
    assert capsys.readouterr().out.splitlines() == [
        "only in the list: 12000000 kHz v 27500000",
        "only in the list: 12100000 kHz v 27500000 stream 5",
        "1 the same, 0 with other parameters, 0 only sent, 2 only in the list",
    ]


def test_command_with_a_wrong_file(files, capsys):
    assert run("read", files("list.xml")) == 2
    assert "not a transport stream" in capsys.readouterr().err
    assert run("read", files("nothing.ts")) == 2
