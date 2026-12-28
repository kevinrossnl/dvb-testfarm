# SPDX-License-Identifier: GPL-2.0-or-later
"""Two safe tests that run on enigma2 for the pc and on a receiver, unchanged.

An example; replace it by your own. They only look: nothing on the device changes.
"""

import xml.etree.ElementTree as ElementTree

import pytest

from dvb_testfarm.wait import wait_until

pytestmark = pytest.mark.dut(impact="safe")


def test_enigma2_runs(dut):
    # On the pc enigma2 starts together with the test.
    wait_until(
        lambda: dut.run(["pidof", "enigma2"]).code == 0, timeout=20, what="enigma2", interval=1
    )


def test_menus_can_be_read(dut):
    """A mistake in one of these files leaves the user without menus or keys."""
    for name in ("menu.xml", "setup.xml", "keymap.xml"):
        content = ElementTree.fromstring(dut.read(f"/usr/share/enigma2/{name}"))
        assert len(content), f"{name} is empty"
