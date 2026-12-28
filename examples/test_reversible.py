# SPDX-License-Identifier: GPL-2.0-or-later
"""Change something on a receiver. dvb-testfarm puts it back; see docs/receiver.md.

    python -m pytest examples/test_reversible.py --dut-config devices.yaml \
        --dut test-receiver --dut-impact=reversible
"""

import time

import pytest

from dvb_testfarm.connect.openwebif import OpenWebif
from dvb_testfarm.settings import Settings

pytestmark = pytest.mark.dut("receiver", impact="reversible")
SETTING = "config.usage.setup_level"


@pytest.mark.parametrize(
    "via",
    [
        "ssh",
        pytest.param("helper", marks=pytest.mark.dut("enigma2.python")),
        pytest.param("openwebif", marks=pytest.mark.dut("openwebif")),
    ],
)
def test_a_setting_after_a_restart(dut, via):
    """The same test through three connections: the test chooses."""
    settings = Settings(dut, via)
    new = "simple" if settings.get(SETTING) != "simple" else "intermediate"

    settings.set(SETTING, new)
    dut.restart()

    assert settings.get(SETTING) == new


@pytest.mark.dut("openwebif")
def test_add_a_timer_and_find_it_in_the_file(dut):
    """Far away in time and switched off, so that nothing is ever recorded."""
    begin = int(time.time()) + 300 * 24 * 60 * 60
    added = OpenWebif(dut).get(
        "/api/timeradd",
        sRef="1:0:1:1:1:1:C00000:0:0:0:",
        begin=begin,
        end=begin + 60,
        name="dvb-testfarm",
        description="",
        disabled=1,
        justplay=1,
    )
    assert added.json()["result"], added.json()["message"]
    dut.restart()

    assert 'name="dvb-testfarm"' in dut.read("/etc/enigma2/timers.xml").decode()


def test_a_file(dut):
    dut.write("/etc/enigma2/userbouquet.dvb-testfarm.tv", b"#NAME A test\n")

    assert dut.read("/etc/enigma2/userbouquet.dvb-testfarm.tv") == b"#NAME A test\n"
