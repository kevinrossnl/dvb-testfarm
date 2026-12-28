# SPDX-License-Identifier: GPL-2.0-or-later
"""Channel numbers of a DVB-T2 network that got lost in a search.

    python -m dvb_testfarm.replay aba2e45423 replays/t14_channel_numbers_dvb_t2.py \
        --dut-config replays/devices.yaml --dut-impact=reversible

openATV enigma2, commit aba2e45423. A network sends the number of every channel in its
NIT. enigma2 keeps those numbers with the namespace of the transponder, and that went
wrong in two ways:

- A network may describe DVB-T2 in short: which system it is, but not the frequency.
  Then there was no namespace, and all numbers were thrown away.
- A second transmitter may send the same transponder at another frequency. The channels
  then got a namespace of their own, and their numbers another one.

The stream is made here, and enigma2 on the pc searches it with a tuner that only
pretends. So this says nothing about the reception of DVB-T2.
"""

import struct

import pytest

from dvb_testfarm.modules import tables
from dvb_testfarm.modules.stream import PretendTuner, Transponder
from dvb_testfarm.replay import control

pytestmark = pytest.mark.dut("enigma2.python", "pretend-tuner", impact="reversible")

TSID, ONID = 0x1001, 0x20FA
FREQUENCY, OTHER = 506000, 546000  # kHz
CHANNELS = [tables.Service(101, "News", number=1), tables.Service(102, "Sport", number=12)]
NUMBERS = {each.name: each.number for each in CHANNELS}


def t2_descriptor(*frequencies):
    """Return the T2 delivery system descriptor of EN 300 468: short without frequencies."""
    data = struct.pack(">BBH", 0x04, 0, 0x8001)  # the kind of descriptor, PLP, system
    if frequencies:
        data += b"\x03\x00"  # one antenna, 8 MHz, and everything else as it comes
        for cell, frequency in enumerate(frequencies, 1):
            data += struct.pack(">HIB", cell, frequency * 100, 0)
    return tables.descriptor(0x7F, data)


def on_air(frequency, *described):
    data = tables.stream(tables.basic(TSID, ONID, CHANNELS, t2_descriptor(*described)), 10)
    return Transponder("dvb-t", frequency, data, tables.RATE)


def numbers(dut, found):
    """Return the number that enigma2 has for each channel that it found, by name."""
    try:
        lines = dut.read("/etc/enigma2/lcndb").decode().splitlines()
    except FileNotFoundError:  # no number at all
        lines = []
    kept = {}
    for line in lines:
        if not line.startswith("#"):
            *channel, _, number = line.split(":")[:6]
            kept[tuple(int(part, 16) for part in channel)] = int(number)
    return {
        name: kept.get(tuple(int(part, 16) for part in reference.split(":")[3:7]))
        for name, reference in found
    }


def test_network_that_does_not_name_the_frequency(dut):
    tuner, transponder = PretendTuner(dut), on_air(FREQUENCY)
    tuner.on_air(transponder)

    found = tuner.scan(transponder, network_search=True)

    assert numbers(dut, found) == NUMBERS


def test_second_transmitter(dut):
    tuner = PretendTuner(dut)
    first, second = (on_air(each, FREQUENCY) for each in (FREQUENCY, OTHER))
    tuner.on_air(first)
    assert numbers(dut, tuner.scan(first, network_search=True)) == NUMBERS

    tuner.on_air(second)
    found = tuner.scan(second, network_search=True)

    assert numbers(dut, found) == NUMBERS


@control
def test_network_that_names_the_frequency(dut):
    tuner, transponder = PretendTuner(dut), on_air(FREQUENCY, FREQUENCY)
    tuner.on_air(transponder)

    found = tuner.scan(transponder, network_search=True)

    assert numbers(dut, found) == NUMBERS
