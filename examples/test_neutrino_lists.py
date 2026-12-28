# SPDX-License-Identifier: GPL-2.0-or-later
"""Does Neutrino take the lists that your program made? See docs/neutrino.md.

    NEUTRINO_LISTS=lists python -m pytest examples/test_neutrino_lists.py \
        --dut-config devices.yaml --dut test-receiver --dut-impact=reversible

`lists` is a folder with satellites.xml, cables.xml and terrestrial.xml, as far as you have
them. Other .xml files below it, such as one for every country, are only read.
"""

import html
import os
import re
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

from dvb_testfarm import si
from dvb_testfarm.connect.neutrino import CONFIG, NeutrinoWeb
from dvb_testfarm.report import evidence
from dvb_testfarm.si.tables import position_name

FOLDER = Path(os.environ.get("NEUTRINO_LISTS", "lists"))
FILES = sorted(path.relative_to(FOLDER).as_posix() for path in FOLDER.rglob("*.xml"))


def list_of(name):
    path = FOLDER / name
    if not path.is_file():
        pytest.skip(f"there is no {name}")
    return path.read_bytes()


@pytest.mark.parametrize("name", FILES)
def test_the_list_says_what_it_means(name):
    """Without a receiver: no number, name or position that Neutrino takes for another."""
    assert si.read_neutrino_list(list_of(name))


@pytest.mark.parametrize("name", ["cables.xml", "terrestrial.xml"])
@pytest.mark.dut("system=neutrino", impact="reversible")
def test_neutrino_starts_with_the_list(dut, name):
    """Neutrino does not say what it read. So this shows that it goes on, not more."""
    new = list_of(name)
    dut.write(f"{CONFIG}/{name}", new)
    dut.restart()

    assert NeutrinoWeb(dut).get("/control/standby").strip() in ("on", "off")
    assert dut.read(f"{CONFIG}/{name}") == new


def dishes(dut):
    """Return the satellites for which a tuner is set up. Cable and antenna have a higher number."""
    text = dut.read(f"{CONFIG}/zapit/frontend.conf").decode()
    found = map(int, re.findall(r"^fe\w+_position_(-?\d+)=", text, re.M))
    return {position for position in found if position < 3600}


def names(services):
    """Return {position: name} of the satellites with channels."""
    found = re.findall(r'<sat name="([^"]*)" position="(-?\d+)"', services.decode())
    return {int(position): html.unescape(name) for name, position in found}


@pytest.mark.dut("system=neutrino", impact="reversible")
def test_neutrino_uses_the_satellites(dut):
    """What Neutrino saves when it stops comes from the list that it started with."""
    new = list_of("satellites.xml")
    listed = {int(each.get("position")): each.get("name") for each in ElementTree.fromstring(new)}
    before, services = dishes(dut), dut.read(f"{CONFIG}/zapit/services.xml")
    dut.write(f"{CONFIG}/satellites.xml", new)
    dut.restart()  # now it has read the list
    dut.stop_program()  # and now it has saved
    after, saved = dishes(dut), dut.read(f"{CONFIG}/zapit/services.xml")
    dut.start_program()

    assert dut.read(f"{CONFIG}/satellites.xml") == new
    lost = ", ".join(map(position_name, sorted(before - after)))
    assert not lost, f"Neutrino forgot how to receive {lost}"
    evidence.step(f"{len(before)} satellites that are set up are still there")
    if saved == services:
        evidence.step("Neutrino did not save its channels, so the names say nothing")
        return
    for position, name in names(saved).items():
        assert name == listed.get(position, name), position_name(position)
