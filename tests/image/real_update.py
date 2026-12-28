# SPDX-License-Identifier: GPL-2.0-or-later
"""Update enigma2 itself in a real image, from a feed of our own. test_real_image.py runs this."""

import pytest

from dvb_testfarm.feed import installed, repack, update

pytestmark = pytest.mark.dut(
    "opkg", "files", "enigma2.restart", "enigma2.python", impact="reversible"
)

MENU = "/usr/share/enigma2/menu.xml"
NEW = "/usr/lib/enigma2/python/Components/Example.py"


def test_enigma2_starts_after_an_update(dut, screens):
    # At its first start enigma2 makes files that have nothing to do with the update.
    screens.wait_until_started()
    dut.restart()
    version = installed(dut)["enigma2"]
    menu = dut.read(MENU).decode()
    changes = {MENU: menu + "<!-- newer -->\n", NEW: "answer = 42\n"}
    # A later revision, however the version ends: 1.2-r1.3 becomes 1.2-r1.3.1.
    newer = repack(dut, "enigma2", f"{version}.1", changes)

    found = update(dut, newer)
    dut.restart()

    print(found)
    assert found.packages == {"enigma2": (version, f"{version}.1")}
    assert found.files.pop(NEW)[0] is None
    assert None not in found.files.pop(MENU)
    # What opkg itself writes down, and what enigma2 does while it runs.
    rest = [path for path in found.files if not path.startswith(("/var/lib/opkg/", "/etc/"))]
    assert rest == []
    assert dut.python("from Components.Example import answer; result = answer") == 42
    screens.open("setup menu").close()
