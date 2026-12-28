# SPDX-License-Identifier: GPL-2.0-or-later
"""Standby, and parental control for one test. Everything is put back; see docs/receiver.md.

    python -m pytest examples/test_standby_parental.py --dut-config devices.yaml \
        --dut test-receiver --dut-impact=reversible
"""

import pytest

pytestmark = pytest.mark.dut("receiver", "enigma2.python", impact="reversible")
CHANNEL = "1:0:19:1:2:3:C00000:0:0:0:"  # does not have to exist: it is never played

# What enigma2 itself made of the files.
ASK = """\
from Components.config import config
from Components.ParentalControl import parentalControl
settings = config.ParentalControl
result = [
    bool(settings.configured.value),
    settings.servicepin[0].value,
    sorted(parentalControl.blacklist),
    bool(settings.config_sections.plugin_browser.value),
]
"""


def test_standby(dut):
    dut.sleep()
    assert dut.asleep()
    assert dut.python("from Screens import Standby; result = Standby.inStandby is not None")

    dut.wake()
    assert dut.asleep() is False
    assert not dut.python("from Screens import Standby; result = Standby.inStandby is not None")


def test_parental_control(dut):
    dut.protect([CHANNEL], menus=["plugin_browser"])

    assert dut.protected()
    assert dut.python(ASK) == [True, 4711, [CHANNEL], True]
