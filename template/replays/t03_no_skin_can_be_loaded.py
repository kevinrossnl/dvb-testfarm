# SPDX-License-Identifier: GPL-2.0-or-later
"""The chosen skin and the default skin are both broken.

    python -m dvb_testfarm.replay a4a2f0a636 replays/t03_no_skin_can_be_loaded.py \
        --dut-config replays/devices.yaml --dut-impact=reversible

openATV enigma2, commit a4a2f0a636. enigma2 first loads an emergency skin, so that
there is a picture if the other skins fail. But when both failed, it looked for
the templates of a skin that was not there, and crashed while it started.
"""

import pytest

from dvb_testfarm.replay import control

COVERS = ["lib/python/skin.py"]
pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")

SKINS = "/usr/share/enigma2"

# The image of a receiver brings an emergency skin. The pc version has none, so
# this is a small one of our own, with the one screen that enigma2 cannot do without.
EMERGENCY = b"""\
<skin>
  <output id="0"><resolution xres="1280" yres="720" bpp="32" /></output>
  <fonts><font filename="DroidSans-Bold.ttf" name="Regular" scale="100" /></fonts>
  <screen name="ScreenSaver" position="0,0" size="1280,720" flags="wfNoBorder">
    <widget name="picture" position="0,0" size="200,100" />
  </screen>
</skin>
"""


def restart(screens, files, broken):
    if screens.dut.properties()["enigma2.variant"] == "openpli":
        pytest.skip("the only skin in the source of OpenPLi is its emergency skin")
    with screens.stopped():
        files.put(f"{SKINS}/skin_default/skin.xml", EMERGENCY)
        if broken:  # a write that stopped halfway
            files.cut(f"{SKINS}/MetrixHD/skin.xml", keep=20)


def test_broken_skins(screens, files):
    restart(screens, files, broken=True)

    message = screens.open("message", text="still here")
    assert message.read().texts["text"] == "still here"


@control
def test_good_skins(screens, files):
    restart(screens, files, broken=False)

    message = screens.open("message", text="still here")
    assert message.read().texts["text"] == "still here"
