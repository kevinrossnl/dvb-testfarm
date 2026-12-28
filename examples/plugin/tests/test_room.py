# SPDX-License-Identifier: GPL-2.0-or-later
import pytest

from dvb_testfarm.screens import Description

pytestmark = pytest.mark.dut("plugin", "enigma2.python", impact="safe")

ROOM = Description(
    "room",
    shows="MessageBox",
    opens="from Plugins.Extensions.Room.plugin import main\nmain(session)",
)


def test_words(dut):
    found = dut.python(
        "from Plugins.Extensions.Room.plugin import in_words\n"
        "result = [in_words(512), in_words(1024)]"
    )
    assert found == ["512 MB", "1.0 GB"]


def test_message(screens):
    message = screens.open(ROOM)
    assert "Free: " in str(message.read().texts)
