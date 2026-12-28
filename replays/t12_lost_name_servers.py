# SPDX-License-Identifier: GPL-2.0-or-later
"""Name servers that the user fills in, and that are gone after a restart.

    python -m dvb_testfarm.replay 5700187e43 replays/t12_lost_name_servers.py \
        --dut-config devices.yaml --dut-impact=reversible

openATV enigma2, commit 5700187e43. In the DNS settings the user can choose
name servers of their own. The part that saves them never heard of that choice:
it went on as if the router decides. With an adapter that uses DHCP it then
wrote the servers nowhere, and after a restart they were gone.

The test uses the screen itself. The image has one adapter with DHCP in
/etc/network/interfaces. There is no DHCP client in the container, so the test
writes in /etc/resolv.conf what such a client puts there. Whether names are
really looked up at the chosen server needs a receiver.
"""

import pytest

from dvb_testfarm.replay import control

pytestmark = pytest.mark.dut("enigma2.python", "enigma2.restart", "kind=image", impact="reversible")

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


def choose_and_restart(dut):
    assert "iface eth0 inet dhcp" in dut.read("/etc/network/interfaces").decode()
    dut.python(CHOOSE)
    dut.write("/etc/resolv.conf", b"nameserver 198.51.100.1\n")
    dut.restart()
    return dut.python(ASK)


def test_servers_after_a_restart(dut):
    assert [192, 0, 2, 53] in choose_and_restart(dut)["servers"]


@control
def test_choice_after_a_restart(dut):
    assert choose_and_restart(dut)["choice"] == "custom"
