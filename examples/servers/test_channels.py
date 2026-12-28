# SPDX-License-Identifier: GPL-2.0-or-later
"""Does TVHeadend find what is on air, with a list of ours?"""

from pathlib import Path

import pytest

from dvb_testfarm.clients.kodi import Kodi
from dvb_testfarm.modules.tables import Service
from dvb_testfarm.services.broadcast import broadcast

LIST = Path(__file__).parent / "lists/dvbv5/dvb-s/Example-1A-19.2E"


@pytest.mark.dut("system=tvheadend", impact="reversible")
def test_the_channels_of_a_list(dut, services):
    data = broadcast([Service(101, "News"), Service(102, "Sport")])
    services.start("satip", files={"on_air.ts": data}, beside=dut, frequencies=[11494])

    loaded = dut.load(LIST)
    assert loaded.refused == loaded.left_out == loaded.changed == []

    found = dut.scan()
    assert [channel.name for channel in found.channels] == ["News", "Sport"]
    assert found.silent == ["12188V"]

    with Kodi(beside=dut) as kodi:
        assert kodi.channels(count=2) == ["News", "Sport"]
        assert kodi.play("News").width == 640
