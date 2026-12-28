# SPDX-License-Identifier: GPL-2.0-or-later
"""EXIT a few times in a row, and then GREEN: a crash that only comes at some speeds.

    pytest replays/t21_key_closes_screen.py --dut-config replays/devices.yaml \
        --dut-impact=reversible --dut-report=out

openATV enigma2, pull request 4184, which was closed and not merged. A receiver
crashed when somebody left the settings of the IMDb plugin with some quick presses
of EXIT and then pressed GREEN. That happened in the first round with the skin
Umbra, and in none of 45 rounds with the skin MetrixHD. The author found that the
crash was already gone in the newest version, also without the change. So there is
no commit to replay, but there are versions to search in:

    python -m dvb_testfarm.search OLD..NEW replays/t21_key_closes_screen.py ...

On the pc it does not happen: none of 45 rounds crashed, with either skin, in
2e18b0a1c9 (12 September 2026), acdf54804d, b1a4f7e102, 2801f1a328 and badd1caf23
(21 December, the version under the pull request). The part of the code that the
pull request changes needs a widget that asks for every key; there was none in the
C++ of these versions. So the cause of the crash on the receiver is still open.

Every test plays 45 rounds: three numbers of EXIT and five speeds, three times.
"""

import pytest

from dvb_testfarm.replay import control
from dvb_testfarm.screens import Description

pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")

SKINS = {"Umbra": "Umbra/skin.xml", "MetrixHD": "MetrixHD/skin.xml"}
IMDB = Description(
    "IMDb settings",
    shows="IMDbSetup",
    opens="from Plugins.Extensions.IMDb.plugin import setup\nsetup(session)",
)
EXITS = (3, 4, 5)
GAPS = (30, 60, 120, 200, 350)  # ms between two presses of EXIT
LATER = 400  # ms from the last EXIT to GREEN
ROUNDS = 45


def sequence(exits, gap):
    return f"{f' +{gap} '.join(['exit'] * exits)} +{LATER} green"


SEQUENCES = [sequence(exits, gap) for exits in EXITS for gap in GAPS]


def open_settings(screens):
    # GREEN may have opened something in the round before.
    for _ in range(10):
        if (screen := screens.current()).name == "InfoBar":
            break
        screen.close()
    screens.open("main menu")  # one more screen for EXIT to close
    screens.open(IMDB)


# A receiver has a second skin, for what the chosen one leaves out. The pc has not, and
# without this screen enigma2 does not start with Umbra.
SCREEN_SAVER = b"""<skin>
<screen name="ScreenSaver" position="0,0" size="1920,1080" flags="wfNoBorder">
<widget name="picture" position="0,0" size="100,100" />
</screen>
</skin>
"""


@pytest.mark.dut("imdb", "umbra")
@pytest.mark.parametrize("skin", SKINS)
def test_leave_the_settings(screens, keys, files, skin):
    if skin == "Umbra":
        files.put("/etc/enigma2/skin_user.xml", SCREEN_SAVER)
    screens.use(skin=SKINS[skin])

    keys.rounds(ROUNDS, SEQUENCES, prepare=lambda: open_settings(screens))


FAULT = """
import ctypes
from enigma import eActionMap
from keyids import KEYIDS

def stop(key, flag):
    if key == KEYIDS["KEY_GREEN"] and flag == 0:
        ctypes.string_at(0)  # reads memory that is not there
    return 0

session.dvb_testfarm_stop = stop
eActionMap.getInstance().bindAction("", -0x7FFFFFFF, stop)
"""


@control
@pytest.mark.dut("imdb")
def test_such_a_crash_is_noticed(screens, keys, dut):
    """With a fault that we add ourselves, every round must count as a crash."""
    from dvb_testfarm.keyseq import CrashedInRounds

    def prepare():
        open_settings(screens)
        dut.python(FAULT)

    with pytest.raises(CrashedInRounds) as caught:
        keys.rounds(2, sequence(3, 60), prepare=prepare)

    rounds = caught.value.rounds
    assert list(rounds.crashes) == [1, 2]
    assert [press.key.name for press in rounds.presses[1]] == ["exit"] * 3 + ["green"]
