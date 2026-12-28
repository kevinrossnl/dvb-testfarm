# SPDX-License-Identifier: GPL-2.0-or-later
"""Screens, pictures, files and a crash in a real image. test_real_image.py runs this."""

import io

import pytest
from PIL import Image

from dvb_testfarm.crash import Enigma2Crash, logs
from dvb_testfarm.wait import wait_until

pytestmark = pytest.mark.dut("enigma2.python", "enigma2.restart", impact="reversible")


def colours(data):
    return Image.open(io.BytesIO(data)).convert("RGB")


def test_open_press_and_read(screens):
    menu = screens.open("setup menu")
    view = menu.read()
    assert view.rows > 3

    menu.press("down")

    assert menu.read().selected != view.selected


def test_a_picture_shows_the_screen_that_is_open(dut, screens):
    menu = screens.open("setup menu")
    opened = colours(menu.picture("the setup menu"))
    size = dut.python(
        "from enigma import getDesktop\n"
        "size = getDesktop(0).size()\n"
        "result = [size.width(), size.height()]"
    )
    assert list(opened.size) == size
    # Letters, and what is behind them.
    assert len(opened.getcolors(1 << 24)) > 20

    menu.press("down")
    assert colours(menu.picture()).tobytes() != opened.tobytes()


def test_files_are_put_back(dut, files):
    path = "/usr/share/enigma2/menu.xml"
    whole = dut.read(path)

    files.cut(path, keep=100)
    assert dut.read(path) == whole[:100]
    files.damage(path)
    assert len(dut.read(path)) == len(whole) and dut.read(path) != whole

    files.put_back()
    assert dut.read(path) == whole


BREAK = """
from Screens.MessageBox import MessageBox

def broken(*words):
    raise KeyError("broken on purpose")

session.openWithCallback(broken, MessageBox, "A message", MessageBox.TYPE_INFO)
"""


def test_a_crash_is_recognised(dut, screens):
    dut.python(BREAK)
    message = screens.wait_for("message")

    with pytest.raises(Enigma2Crash) as caught:
        message.press("ok")
        # enigma2 itself can go on for a while after that, to show a message.
        wait_until(lambda: logs(dut, dut.crash_folders), 60, "a crash log")
        screens.current()

    assert "broken on purpose" in caught.value.crash.error
