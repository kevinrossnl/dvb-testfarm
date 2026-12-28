# SPDX-License-Identifier: GPL-2.0-or-later
"""A list of channels that ends halfway a line, for example after a full disk.

    python -m dvb_testfarm.replay 89daf8f345 replays/t09_cut_off_bouquet.py \
        --dut-config replays/devices.yaml

openATV enigma2, commit 89daf8f345. `bouquets.tv` names the lists with channels,
each between quotes. When the last quote was missing, enigma2 counted the
length of the name wrong and stopped, at every start.
"""

import pytest

from dvb_testfarm.replay import control

COVERS = ["lib/dvb/db.*"]
pytestmark = pytest.mark.dut("enigma2.python", impact="safe")

FOLDER = "/etc/enigma2"
LINE = '#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.{}.tv" ORDER BY bouquet\n'
WHOLE = "#NAME Bouquets (TV)\n" + LINE.format("first") + LINE.format("second")
CUT_OFF = WHOLE[: WHOLE.index("second") + 3]

LISTS = """
from enigma import eServiceCenter, eServiceReference

root = eServiceReference('1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "bouquets.tv" ORDER BY bouquet')
result = [path.split('"')[1] for path in eServiceCenter.getInstance().list(root).getContent("S")]
"""


def lists_after_start(dut, index):
    dut.stop_enigma2()  # the files are read at a start
    for name in ("first", "second"):
        text = f"#NAME {name}\n#SERVICE 1:0:1:1:1:1:C00000:0:0:0:\n#DESCRIPTION one\n"
        dut.write(f"{FOLDER}/userbouquet.{name}.tv", text.encode())
    dut.write(f"{FOLDER}/bouquets.tv", index.encode())
    dut.start_enigma2()
    return dut.python(LISTS)


def test_cut_off(dut):
    assert "userbouquet.first.tv" in lists_after_start(dut, CUT_OFF)
    # What was not complete is not thrown away.
    assert dut.read(f"{FOLDER}/bouquets.tv").decode() == CUT_OFF
    assert dut.read(f"{FOLDER}/userbouquet.second.tv")


@control
def test_whole(dut):
    found = lists_after_start(dut, WHOLE)
    assert {"userbouquet.first.tv", "userbouquet.second.tv"} <= set(found)
