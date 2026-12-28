# SPDX-License-Identifier: GPL-2.0-or-later
"""Name servers that the user fills in, and that are gone after a restart, on a receiver.

    python -m dvb_testfarm.replay 5700187e43 replays/t12_lost_name_servers_receiver.py \
        --dut-config devices.yaml --dut test-receiver --dut-impact=reversible

openATV enigma2, commit 5700187e43. In the DNS settings the user can choose name
servers of their own. The part that saves them never heard of that choice: it went on
as if the router decides. With an adapter that uses DHCP it then wrote the servers
nowhere, and after a restart they were gone.

Everything runs in the enigma2 of the receiver, but no file of the network changes: a
copy lies over each of them. Nothing here starts the network again. So this does not
show what the DHCP client of the receiver does with the servers after a real restart.
"""

import pytest

from dvb_testfarm.replay import control

pytestmark = pytest.mark.dut("enigma2.python", "enigma2.restart", "receiver", impact="reversible")

NETWORK = ["/etc/network/interfaces", "/etc/resolv.conf"]
WIFI = "ls /etc/wpa_supplicant.*.conf 2>/dev/null; true"

CHOOSE = """
from Components.config import config
from Screens.NetworkSetup import DNSSettings

screen = session.open(DNSSettings)
config.usage.dns.value = "custom"
screen.createSetup()
screen.dnsServerItems[0][1].value = [192, 0, 2, 53]
screen.keySave()
"""

ASK = """
from Components.config import config
from Components.NetworkManager import networkManager

result = {"choice": config.usage.dns.value, "servers": networkManager.nameserverConfig.servers}
"""


@pytest.fixture
def safe_network(dut):
    """What enigma2 writes about the network goes to copies."""
    if dut.run(["sh", "-c", WIFI]).stdout:
        pytest.skip("Wi-Fi is set up, and enigma2 would write the file with its password")
    for path in NETWORK:
        dut.cover(path)
        dut.keep(f"{path}.bak")  # enigma2 makes a copy before it writes
    if "inet dhcp" not in dut.read(NETWORK[0]).decode():
        pytest.skip("no adapter uses DHCP, and without it the fault does not show")


def choose_and_restart(dut):
    dut.python(CHOOSE)
    # The DHCP client writes this whenever it asks for an address again.
    dut.write("/etc/resolv.conf", b"nameserver 198.51.100.1\n")
    dut.restart()
    return dut.python(ASK)


def test_servers_after_a_restart(dut, safe_network):
    assert [192, 0, 2, 53] in choose_and_restart(dut)["servers"]


@control
def test_choice_after_a_restart(dut, safe_network):
    assert choose_and_restart(dut)["choice"] == "custom"
