# SPDX-License-Identifier: GPL-2.0-or-later
"""A number key without a menu line, in the shutdown menu.

    python -m dvb_testfarm.replay e9cdbd4f9e replays/t02_shutdown_menu_number_key.py \
        --dut-config replays/devices.yaml

openATV enigma2, commit e9cdbd4f9e. In a menu a number chooses a line. For a number
without a line the menu asks the info bar to show that the key does nothing. The
power key puts itself in the place of the info bar while its menu is open, and it
cannot show that: enigma2 crashed.
"""

import pytest

from dvb_testfarm.replay import control

COVERS = ["lib/python/Screens/Menu.py"]
pytestmark = pytest.mark.dut("enigma2.python", impact="safe")


@pytest.fixture
def menu(screens):
    # With the key, not with `open`: only then the power key takes that place.
    return screens.current().press("power", long=True, opens="shutdown menu")


def test_number_without_a_line(menu):
    before = menu.read()

    menu.press("0")

    assert menu.read() == before


@control
def test_other_key(menu):
    before = menu.read().line
    if not before:
        pytest.skip("the skin on the pc does not draw this menu of OpenViX")

    menu.press("down")

    assert menu.read().line != before
