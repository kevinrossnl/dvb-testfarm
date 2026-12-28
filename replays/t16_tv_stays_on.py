# SPDX-License-Identifier: GPL-2.0-or-later
"""A tv that stays on when the receiver goes to standby.

    python -m dvb_testfarm.replay 205f1fdae0 replays/t16_tv_stays_on.py \
        --dut-config replays/devices.yaml --dut-impact=reversible

openATV enigma2, commit 205f1fdae0. When the receiver goes to standby, enigma2
tells the tv to do the same, over CEC. Some tvs only listen when that message is
for everyone. enigma2 left that one out when the tv was showing the receiver: the
usual case. It did send it when the tv was showing something else.

Tested here is what enigma2 says on the line. Only the driver is imitated; see
docs/remote.md. Which tvs need the message for everyone is NOT tested, because
that takes a tv. The control `test_nothing_is_lost` shows that the message is not
missing because of the imitation: enigma2 writes in its own log what it sends,
and that is exactly what was on the line.
"""

import re

import pytest

from dvb_testfarm.modules.cec import BROADCAST
from dvb_testfarm.modules.cec_pc import PcObserver
from dvb_testfarm.replay import control

pytest_plugins = ["dvb_testfarm.modules.cec"]
pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")

TV, TUNER, PLAYER = 0, 3, 4
RECEIVER_ADDRESS, PLAYER_ADDRESS = (0x10, 0x00), (0x20, 0x00)  # which HDMI port of the tv
ON, STANDBY = 0, 1

GO_TO_STANDBY = """
from Screens.Standby import Standby

session.open(Standby)
"""


@pytest.fixture
def cec_observer(dut):
    return PcObserver(dut)


@pytest.fixture
def tv(cec):
    """The tv is on and shows the receiver, and enigma2 has nothing more to say."""
    cec.wait_for("active source", *RECEIVER_ADDRESS, sender=TUNER, timeout=60)
    cec.wait_for("give device power status", to=TV)
    answer = cec.send("report power status", ON, to=TUNER)
    cec.wait_for("active source", *RECEIVER_ADDRESS, sender=TUNER, after=answer)
    return cec


def show_player(cec):
    """Let the tv show another device."""
    cec.send("active source", *PLAYER_ADDRESS, sender=PLAYER)


def show_receiver(cec):
    """Choose the receiver on the tv."""
    asked = cec.send("set stream path", *RECEIVER_ADDRESS)
    cec.wait_for("active source", *RECEIVER_ADDRESS, sender=TUNER, after=asked)


def go_to_standby(dut, cec):
    """Go to standby, and return the addresses that enigma2 sent `standby` to."""
    dut.python(GO_TO_STANDBY)
    # The answer comes after everything that enigma2 said before it.
    asked = cec.send("give device power status", to=TUNER)
    cec.wait_for("report power status", STANDBY, sender=TUNER, after=asked)
    return [message.to for message in cec.find("standby", sender=TUNER)]


@pytest.mark.parametrize("chosen_by", ["receiver", "tv"])
def test_tv_shows_the_receiver(dut, tv, chosen_by):
    if chosen_by == "tv":
        show_player(tv)
        show_receiver(tv)

    told = go_to_standby(dut, tv)

    assert TV in told  # only for the tv: in both versions
    assert BROADCAST in told, "enigma2 did not send `standby` to everyone, so the tv can stay on"


@control
def test_tv_shows_something_else(dut, tv):
    show_player(tv)

    told = go_to_standby(dut, tv)

    assert TV in told and BROADCAST in told


@control
def test_nothing_is_lost(dut, tv):
    go_to_standby(dut, tv)

    log = dut.read("/tmp/enigma2.log").decode(errors="replace")
    said = [bytes.fromhex(line) for line in re.findall(r"CEC\] send message((?: \w\w)+)", log)]
    # The log starts with the address of the other side; the rest is the same.
    seen = [bytes([message.to]) + message.frame[1:] for message in tv.messages if not message.sent]
    last = bytes([TV, 0x90, STANDBY])
    assert seen[: seen.index(last)] == said[: said.index(last)]
