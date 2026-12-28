# SPDX-License-Identifier: GPL-2.0-or-later
"""The lists of Neutrino: read as Neutrino reads them, and next to those of enigma2."""

import pytest

from dvb_testfarm import si

SATELLITES = b"""<?xml version="1.0" encoding="UTF-8"?>
<satellites>
  <sat name="Example East" flags="1" position="192">
    <transponder frequency="11494000" symbol_rate="22000000" polarization="0" fec_inner="3"
      system="1" modulation="2" />
    <transponder frequency="12000000" symbol_rate="27500000" polarization="1" fec_inner="15" />
    <transponder frequency="12100000" symbol_rate="27500000" polarization="2" fec_inner="9"
      system="1" modulation="3" is_id="5" pls_mode="1" pls_code="7" />
  </sat>
  <sat name="Example West" position="-8" />
</satellites>
"""
CABLES = b"""<cables>
  <cable name="Example" flags="9">
    <transponder frequency="156000" symbol_rate="6900000" fec_inner="9" modulation="5" system="0" />
    <transponder frequency="164000000" symbol_rate="6875000" fec_inner="3" modulation="3" />
  </cable>
</cables>
"""
TERRESTRIAL = b"""<locations>
  <terrestrial name="Example" flags="5">
    <transponder frequency="506000" bandwidth="0" constellation="3" transmission_mode="5"
      code_rate_HP="5" code_rate_LP="8" guard_interval="7" hierarchy="4" system="1" plp_id="1" />
    <transponder frequency="226500000" bandwidth="1" constellation="6" code_rate_HP="9"
      system="0" />
    <transponder frequency="174928" bandwidth="3" constellation="0" code_rate_HP="2" />
  </terrestrial>
</locations>
"""


def test_satellites():
    listed = si.read_neutrino_list(SATELLITES)

    assert list(listed) == ["19.2E", "0.8W"]
    assert listed["0.8W"] == []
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
    assert (second["generation"], second["modulation"], second["fec"]) == (1, "auto", "none")
    assert (third["stream"], third["pls"], third["fec"]) == (5, 7, "9/10")


def test_the_same_number_is_another_modulation_than_in_enigma2():
    in_enigma2 = si.read_list(SATELLITES.replace(b'fec_inner="15"', b'fec_inner="0"'))
    assert in_enigma2["19.2E"][2]["modulation"] == "16qam"
    assert si.read_neutrino_list(SATELLITES)["19.2E"][2]["modulation"] == "8apsk"


def test_cables():
    """The numbers are those of Linux, and a frequency can be in Hz."""
    assert si.read_neutrino_list(CABLES) == {
        "Example": [
            {
                "system": "dvb-c",
                "frequency": 156000,
                "symbol_rate": 6900000,
                "fec": "auto",
                "modulation": "256qam",
            },
            {
                "system": "dvb-c",
                "frequency": 164000,
                "symbol_rate": 6875000,
                "fec": "3/4",
                "modulation": "64qam",
            },
        ]
    }


def test_terrestrial():
    first, second, third = si.read_neutrino_list(TERRESTRIAL)["Example"]
    assert first == {
        "system": "dvb-t",
        "frequency": 506000,
        "generation": 2,
        "bandwidth": 8,
        "modulation": "64qam",
        "fec": "5/6",
        "plp": 1,
    }
    assert second == {
        "system": "dvb-t",
        "frequency": 226500,
        "generation": 1,
        "bandwidth": 7,
        "modulation": "auto",
        "fec": "auto",
    }
    # Without `system` it is DVB-T2.
    assert (third["generation"], third["bandwidth"], third["plp"]) == (2, "auto", 0)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (b"<bouquets/>", "not a list of Neutrino: it begins with <bouquets>"),
        (
            SATELLITES.replace(b'position="-8"', b'position="192"'),
            "Example West: 19.2E is in the list twice, and Neutrino keeps only the last one",
        ),
        (
            CABLES.replace(b"</cables>", b'<cable name="Example"/></cables>'),
            "Example: this name is in the list twice",
        ),
        (SATELLITES.replace(b'modulation="2"', b'modulation="9"'), "Example East: modulation 9"),
        (SATELLITES.replace(b'fec_inner="3"', b'fec_inner="12"'), "Example East: fec_inner 12"),
        (CABLES.replace(b'modulation="5"', b'modulation="9"'), "Example: modulation 9"),
        (TERRESTRIAL.replace(b'bandwidth="1"', b'bandwidth="8"'), "Example: bandwidth 8"),
        (
            SATELLITES.replace(b'frequency="12000000" ', b""),
            "Example East: a transponder without frequency",
        ),
        (b'<satellites><sat position="192"/></satellites>', "an entry without a name"),
    ],
)
def test_what_neutrino_would_read_wrongly(source, message):
    with pytest.raises(ValueError, match=message):
        si.read_neutrino_list(source)


@pytest.mark.parametrize(
    ("root", "entry", "most"), [("cables", "cable", 255), ("locations", "terrestrial", 239)]
)
def test_more_than_neutrino_can_tell_apart(root, entry, most):
    def many(count):
        return "".join(
            [f"<{root}>", *(f'<{entry} name="{n}"/>' for n in range(count)), f"</{root}>"]
        ).encode()

    assert len(si.read_neutrino_list(many(most))) == most
    with pytest.raises(ValueError, match=f"{most + 1} entries, and Neutrino can have {most}"):
        si.read_neutrino_list(many(most + 1))


def test_next_to_the_list_of_enigma2():
    """Two lists of the same signals say the same in these words."""
    enigma2 = SATELLITES.replace(b'modulation="3"', b'modulation="0"').replace(b'"15"', b'"0"')
    result = si.with_list(
        si.read_list(enigma2)["19.2E"], si.read_neutrino_list(SATELLITES)["19.2E"]
    )
    assert (result.same, result.different, result.only_sent, result.only_listed) == (3, [], [], [])
