# SPDX-License-Identifier: GPL-2.0-or-later
"""The real Kodi and the real TVHeadend, in Docker. Skipped without it, and in CI."""

import os
import shutil
import subprocess

import pytest

from dvb_testfarm.clients.kodi import Kodi
from dvb_testfarm.config import parse_config
from dvb_testfarm.modules.tables import Service
from dvb_testfarm.needs import Needs
from dvb_testfarm.places.base import build_places, load_kinds
from dvb_testfarm.secrets import SecretStore
from dvb_testfarm.services import Services
from dvb_testfarm.services.broadcast import broadcast

CABLE = """[CHANNEL]
	DELIVERY_SYSTEM = DVBC/ANNEX_A
	FREQUENCY = 114000000
	SYMBOL_RATE = 6875000
	INNER_FEC = AUTO
	MODULATION = QAM/64
"""


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")


@pytest.fixture
def dut():
    config = parse_config({"devices": {"tv": {"kind": "tvheadend"}}})
    (place,) = build_places(config, load_kinds(config), SecretStore({}))
    try:
        place.prepare(Needs(), "a test")
        yield place
    finally:
        place.release()
        place.close()


@pytest.fixture
def signal(dut, tmp_path):
    """TVHeadend with two channels, and the server that sends them."""
    farm = Services()
    try:
        data = broadcast([Service(1, "First"), Service(2, "Zigö")])
        server = farm.start("satip", files={"on_air.ts": data}, beside=dut)
        path = tmp_path / "nl-Example"
        path.write_text(CABLE)
        dut.load(path)
        assert len(dut.scan().channels) == 2
        yield server
    finally:
        farm.stop()


def test_the_client_the_channels_and_a_picture(dut, signal):
    with Kodi(dut) as kodi:
        client = kodi.client()
        assert client["enabled"] and client["connected"]
        assert [row["type"] for row in dut.rows("status/connections")] == ["HTSP"]
        assert kodi.channels(count=2) == [channel.name for channel in dut.channels()]

        shown = kodi.play("Zigö")

    assert shown.channel == "Zigö"
    assert (shown.width, shown.height) == (640, 360)
    assert shown.seconds >= 3 and shown.pictures > 1


def test_a_channel_without_a_signal_does_not_play(dut, signal):
    """Otherwise "it plays" would say nothing."""
    with Kodi(dut) as kodi:
        signal.vanish()
        with pytest.raises(AssertionError, match="First does not play"):
            kodi.play("First", limit=20)
        signal.come_back()


def test_a_channel_that_kodi_does_not_have(dut, signal):
    with Kodi(dut) as kodi, pytest.raises(ValueError, match="Third"):
        kodi.play("Third")


def test_kodi_without_a_server(dut):
    """The client is there, and says that it has no connection."""
    dut.stop_program()
    with Kodi(dut) as kodi:
        client = kodi.client()
        assert client["enabled"] and not client["connected"]
        assert kodi.channels() == []
