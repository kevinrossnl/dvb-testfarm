# SPDX-License-Identifier: GPL-2.0-or-later
"""What a test says about the parameters of a transponder, and about the lists of enigma2."""

import re

import pytest

from dvb_testfarm.modules.stream import (
    LISTS,
    SETTINGS,
    PretendTuner,
    Transponder,
    exactly,
    in_words,
)


@pytest.mark.parametrize(
    ("system", "strict", "properties"),
    [
        (
            "dvb-s",
            {"generation": 2, "modulation": "8psk", "fec": "3/4", "stream": 5, "pls": 7},
            {17: 6, 4: 9, 9: 3, 42: 5, 70: 7},
        ),
        (
            "dvb-s",
            {"generation": 2, "modulation": "qpsk", "fec": "auto", "stream": None, "pls": 0},
            {17: 6, 4: 0, 9: 9, 42: 0xFFFFFFFF, 70: 0},
        ),
        ("dvb-c", {"modulation": "256qam", "fec": "auto"}, {17: 1, 4: 5, 9: 9}),
        (
            "dvb-t",
            {"generation": 2, "modulation": "64qam", "fec": "2/3", "bandwidth": 8.0, "plp": 1},
            {17: 16, 4: 3, 36: 2, 5: 8000000, 42: 1},
        ),
    ],
)
def test_words_and_numbers(system, strict, properties):
    """What enigma2 asked for in these words, gives a lock on a transponder that has them."""
    assert in_words({str(name): value for name, value in properties.items()}) == strict
    known = {name: value for name, value in strict.items() if value != "auto"}
    for name, values in exactly(system, known):
        assert properties[name] in values


def test_an_ordinary_transponder_of_dvb_s_has_no_stream():
    assert exactly("dvb-s", {"stream": None}) == [[42, [0xFFFFFFFF, None]]]


@pytest.mark.parametrize(
    ("system", "strict", "message"),
    [
        ("dvb-c", {"stream": 1}, "unknown for dvb-c: stream; known: modulation, fec"),
        ("dvb-s", {"modulation": "8PSK"}, "modulation must be one of qpsk"),
        ("dvb-t", {"generation": 3}, "generation must be one of 1, 2"),
    ],
)
def test_mistakes(system, strict, message):
    with pytest.raises(ValueError, match=message):
        exactly(system, strict)


def test_transponder_as_a_key():
    one = Transponder("dvb-c", 306000, b"", 1, strict={"fec": "3/4"})
    assert {one: 1}[one] == 1


class Device:
    def __init__(self, *answers):
        self.files = {SETTINGS: b"config.a=1\nconfig.Nims.0.dvbs.diseqcA=100\nconfig.b=2\n"}
        self.calls, self.answers = [], list(answers)

    def read(self, path):
        return self.files[path]

    def write(self, path, data):
        assert self.calls == ["stop"], "enigma2 would write over it"
        self.files[path] = data

    def stop_enigma2(self):
        self.calls.append("stop")

    def start_enigma2(self):
        self.calls.append("start")

    def python(self, source):
        compile(source, "test", "exec")
        self.calls.append(source)
        return self.answers.pop(0)


def test_other_lists():
    device = Device()

    PretendTuner(device).use_lists(satellites=b"<satellites/>", position=-8)

    assert device.calls == ["stop", "start"]
    assert device.files[f"{LISTS}/satellites.xml"] == b"<satellites/>"
    assert f"{LISTS}/cables.xml" not in device.files
    assert device.files[SETTINGS].splitlines() == [
        b"config.a=1",
        b"config.b=2",
        b"config.Nims.0.dvbs.diseqcA=3592",
        b"config.Nims.0.diseqcA=3592",  # the name in OpenPLi and OpenViX
    ]


def test_search_with_the_list():
    device = Device(2, None, [None, []], ["done", []], ["done", [["News", "1:0:1"]]])

    assert PretendTuner(device).scan_list("dvb-s", position=192) == [("News", "1:0:1")]
    assert re.search(r"getInitialTransponderList\(transponders, 192\)", device.calls[1])
    assert "feid=0" in device.calls[1]


def test_a_list_without_transponders():
    for system, text in (("dvb-s", "at 192$"), ("dvb-c", "dvb-c$"), ("dvb-t", "in Elsewhere$")):
        with pytest.raises(AssertionError, match=text):
            PretendTuner(Device(0)).scan_list(system, position=192, region="Elsewhere")
