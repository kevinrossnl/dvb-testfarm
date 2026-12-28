# SPDX-License-Identifier: GPL-2.0-or-later
"""A search that stops before every channel was sent.

    python -m dvb_testfarm.replay autobouquetsmaker.commit=bd9786c \
        replays/t13_sdt_idle_timeout.py --dut-config replays/devices.yaml

AutoBouquetsMaker of oe-alliance, commit bd9786c. It takes back b129f53 of a day
earlier, which stopped reading the names of the channels when nothing new came
for five seconds. A network has ten seconds to repeat the names on its other
transponders (ETSI TR 101 211), so a transponder that is only sent once in that
time could be missed, with all of its channels. Nothing tells the user.

The stream is made here, with exactly such a network of three transponders. The
search runs in enigma2 on the pc, with tuners that only pretend. The plugin is
not changed: it tunes, reads from the demux and writes its bouquets itself.
"""

import pytest

from dvb_testfarm.modules import tables
from dvb_testfarm.modules.stream import POSITION, PretendTuner, Transponder
from dvb_testfarm.replay import control
from dvb_testfarm.wait import wait_until

pytestmark = pytest.mark.dut(
    "enigma2.python", "pretend-tuner", "autobouquetsmaker", impact="reversible"
)

ONID = 0x20FA
FREQUENCY = 11000000
SYMBOL_RATE = 22000000
PROVIDER = "sat_pretend"
CONFIGURATION = f"""<provider>
    <name>Pretend</name>
    <streamtype>dvbs</streamtype>
    <protocol>lcn</protocol>
    <transponder orbital_position="{POSITION}" frequency="{FREQUENCY}"
        symbol_rate="{SYMBOL_RATE}" polarization="0" fec_inner="3" inversion="2"
        system="1" modulation="2" roll_off="0" pilot="2" tsid="1" onid="{ONID}"
        nit_other_table_id="0x00"/>
    <sections><section number="1">Pretend</section></sections>
    <servicehacks><![CDATA[ ]]></servicehacks>
</provider>
"""
START = f"""
from Components.config import config
from Plugins.SystemPlugins.AutoBouquetsMaker.scanner.scan import AutoBouquetsMaker

# Its own look shows a picture for the lock, and that stops this enigma2 with an
# AssertionError in Converter/FrontendInfo.py. What it does stays the same.
AutoBouquetsMaker.skin = '<screen position="center,center" size="600,100"/>'
config.autobouquetsmaker.providers.value = "{PROVIDER}::1:"
session.dvb_testfarm_done = False

def closed(*arguments):
    session.dvb_testfarm_done = True

session.openWithCallback(closed, AutoBouquetsMaker)
"""


def search(dut, last_every, last_first):
    """Search on a network of which the last transponder is sent at these times."""
    channels = {
        1: [tables.Service(101, "News", number=1)],
        2: [tables.Service(201, "Sport", number=2)],
        3: [tables.Service(301, "Films", number=3), tables.Service(302, "Music", number=4)],
    }
    network = [
        (
            tsid,
            ONID,
            tables.satellite(FREQUENCY + tsid * 40000 - 40000, POSITION, "h", SYMBOL_RATE)
            + tables.numbers(services),
        )
        for tsid, services in channels.items()
    ]
    data = tables.stream(
        [
            tables.Table(tables.NIT, tables.nit(ONID, network), 1),
            tables.Table(tables.SDT, tables.sdt(1, ONID, channels[1]), 1),
            tables.Table(tables.SDT, tables.sdt(2, ONID, channels[2], other=True), 1),
            tables.Table(
                tables.SDT, tables.sdt(3, ONID, channels[3], other=True), last_every, last_first
            ),
        ],
        seconds=10,
    )
    PretendTuner(dut).on_air(
        Transponder("dvb-s", FREQUENCY, data, tables.RATE, "h", SYMBOL_RATE),
    )
    folder = "/etc/enigma2/AutoBouquetsMaker/providers"
    assert dut.run(["mkdir", "-p", folder]).code == 0
    dut.write(f"{folder}/{PROVIDER}.xml", CONFIGURATION.encode())
    dut.python(START)
    wait_until(lambda: dut.python("result = session.dvb_testfarm_done"), 90, "the search")
    return [
        line.strip()
        for line in dut.read("/etc/enigma2/lamedb").decode().splitlines()
        if line.strip() in ("News", "Sport", "Films", "Music")
    ]


def test_transponder_that_is_sent_every_ten_seconds(dut):
    found = search(dut, last_every=10, last_first=9.5)

    assert sorted(found) == ["Films", "Music", "News", "Sport"]


@control
def test_transponder_that_is_sent_every_second(dut):
    found = search(dut, last_every=1, last_first=0)

    assert sorted(found) == ["Films", "Music", "News", "Sport"]
