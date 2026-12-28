# SPDX-License-Identifier: GPL-2.0-or-later
"""Text with a percent sign, typed on the remote control of OpenWebif.

    python -m dvb_testfarm.replay openwebif.commit=1153108c \
        replays/t06_typed_percent_sign.py \
        --dut-config replays/devices.yaml --dut-impact=reversible

OpenWebif, commit 1153108c. Text in an address is encoded, and `%41` stands for
an A. OpenWebif decoded the text twice. So somebody who typed `%41` in a
password got an A. The answer to the request did show the right text, so look
at what arrives in enigma2.

Tested here is the server: what OpenWebif does with a request. The same commit
changes JavaScript as well, and that is NOT tested, because it takes a browser:
the page put the text in the address without encoding it, so that everything
after a `#` was lost. The control shows that the server never had that problem:
a `#` that is sent well was typed before the commit too.
"""

import pytest

from dvb_testfarm.connect.openwebif import OpenWebif
from dvb_testfarm.replay import control

COVERS = ["plugin/controllers/*"]  # of OpenWebif
pytestmark = pytest.mark.dut(
    "enigma2.python", "openwebif", "enigma2.commit=2801f1a328af", impact="reversible"
)

OPEN_KEYBOARD = """
from Screens.VirtualKeyBoard import VirtualKeyBoard

session.open(VirtualKeyBoard, title="Password", text="")
"""


def typed(dut, text):
    """Type text with OpenWebif in the keyboard on the screen; return what is there then."""
    dut.python(OPEN_KEYBOARD)
    answer = OpenWebif(dut).get("/api/remotecontrol", text=text)
    assert answer.json()["result"] is True
    # The keys were handled before the answer came: enigma2 does one thing at a time.
    screen, found = dut.python(
        "screen = session.current_dialog\n"
        "result = [type(screen).__name__, screen['text'].getText()]"
    )
    assert screen == "VirtualKeyBoard"
    return found


def test_percent_sign_with_a_number(dut):
    assert typed(dut, "secret%41") == "secret%41"


@control
@pytest.mark.parametrize("text", ["abc", "a#b+c&d=e?", "100% sure"])
def test_other_text(dut, text):
    assert typed(dut, text) == text
