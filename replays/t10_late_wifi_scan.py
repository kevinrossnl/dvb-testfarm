# SPDX-License-Identifier: GPL-2.0-or-later
"""Choose a Wi-Fi network while enigma2 is still searching again.

    python -m dvb_testfarm.replay 4d6030b297 replays/t10_late_wifi_scan.py \
        --dut-config replays/devices.yaml --dut-impact=reversible

openATV enigma2, commit 4d6030b297. Choosing a network closes the screen, but the
search went on. Its answer then came to a screen that no longer existed, and
enigma2 crashed.

There is no Wi-Fi here: the test takes the place of the program that searches, and
decides when it answers. An adapter that does not exist gets `iwlist`; for `iw`
the kernel must know the adapter. The commit repaired both in the same place.
"""

import pytest

from dvb_testfarm.late import SlowProgram
from dvb_testfarm.replay import control
from dvb_testfarm.screens import Description

pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")

SCAN = Description(
    "Wi-Fi scan",
    shows="NetworkWiFiScan",
    opens="""
from Components.NetworkManager import Adapter, NetInfo
from Screens.NetworkSetup import NetworkWiFiScan

session.open(NetworkWiFiScan, Adapter("wlan7", isWiFi=True, netInfo=NetInfo(up=True)))
""",
)

# One network with WPA3, the way `iwlist` tells it.
FOUND = """\
wlan7     Scan completed :
          Cell 01 - Address: 02:00:00:00:00:01
                    Channel:6
                    Frequency:2.437 GHz (Channel 6)
                    Quality=60/70  Signal level=-50 dBm
                    Encryption key:on
                    ESSID:"example"
                    IE: IEEE 802.11i/WPA2 Version 1
                        Group Cipher : CCMP
                        Pairwise Ciphers (1) : CCMP
                        Authentication Suites (1) : unknown (8)
"""


@pytest.fixture
def iwlist(dut, files):
    return SlowProgram(dut, files, "/sbin/iwlist")


@pytest.fixture
def scan(screens, iwlist):
    """The screen, after it has found one network."""
    screens.describe(SCAN)
    screen = screens.open("Wi-Fi scan")
    iwlist.wait_for_start().answer(FOUND)
    assert "example" in screen.read().line
    return screen


def test_choose_while_searching_again(scan, screens, iwlist):
    scan.press("yellow")
    search = iwlist.wait_for_start()
    scan.press("ok")
    assert screens.current().name != "NetworkWiFiScan"

    if search.is_running():  # after the commit the screen stops it
        search.answer(FOUND)

    # Without the commit this raises the crash.
    assert screens.current().name != "NetworkWiFiScan"


@control
def test_choose_after_searching_again(scan, screens, iwlist):
    scan.press("yellow")
    iwlist.wait_for_start().answer(FOUND)
    assert "example" in scan.read().line

    scan.press("ok")

    assert screens.current().name != "NetworkWiFiScan"


@control
def test_leave_while_searching(scan, screens, iwlist):
    scan.press("yellow")
    search = iwlist.wait_for_start()

    scan.close()

    assert not search.is_running()
    assert screens.current().name != "NetworkWiFiScan"
