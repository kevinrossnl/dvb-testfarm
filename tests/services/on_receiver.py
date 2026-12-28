# SPDX-License-Identifier: GPL-2.0-or-later
"""Tests that take a real receiver. pytest does not collect them by itself:

    pytest tests/services/on_receiver.py --dut=NAME --dut-impact=reversible \
        --dut-config=FILE --services-address=ADDRESS

They have not run on a receiver yet.
"""

import json
import shlex

import pytest

MOUNTED = "/media/net/dvb-testfarm"
LIMIT = 20  # seconds in which enigma2 has to answer while the share is away


def ask_enigma2(dut, question):
    """Ask enigma2 something through OpenWebif, on the receiver itself."""
    address = shlex.quote(f"http://127.0.0.1/api/{question}")
    done = dut.run(["sh", "-c", f"wget -q -T {LIMIT} -O - {address}"], timeout=LIMIT + 10)
    assert done.code == 0, f"enigma2 does not answer {question}: {done.stderr}"
    return json.loads(done.stdout)


def mount(dut, share):
    if share.name == "smb":
        words = ["mount", "-t", "cifs", f"//{share.host}/media", MOUNTED]
        words += ["-o", f"guest,port={share.port},vers=3.0,soft"]
    else:
        words = ["mount", "-t", "nfs", f"{share.host}:/media", MOUNTED]
        words += ["-o", f"vers=4,port={share.port},soft,timeo=50,retrans=2"]
    done = dut.run(words, timeout=60)
    assert done.code == 0, done.stderr


@pytest.mark.dut("receiver", impact="reversible")
@pytest.mark.parametrize("how", ["refused", "silent"])
@pytest.mark.parametrize("name", ["smb", "nfs"])
def test_share_that_goes_away_and_comes_back(dut, services, name, how):
    share = services.start(name, beside=dut)
    movies = f"movielist?dirname={MOUNTED}/"
    dut.run(["mkdir", "-p", MOUNTED])
    try:
        mount(dut, share)
        assert "test.ts" in json.dumps(ask_enigma2(dut, movies))
        with share.away(how):
            # The list itself may fail or be empty, but enigma2 has to go on.
            address = shlex.quote(f"http://127.0.0.1/api/{movies}")
            dut.run(["sh", "-c", f"wget -q -T {LIMIT} -O - {address}"], timeout=LIMIT + 10)
            ask_enigma2(dut, "statusinfo")
        assert "test.ts" in json.dumps(ask_enigma2(dut, movies))
    finally:
        dut.run(["umount", "-l", MOUNTED], timeout=60)
        dut.run(["rmdir", MOUNTED])


@pytest.mark.dut("receiver", "wifi.test_network", impact="safe")
def test_wifi_test_network_is_in_range(dut):
    """`wifi.test_network` in `properties` is the name of a network that is only for tests."""
    name = dut.device.properties["wifi.test_network"]
    found = dut.run(["sh", "-c", "iw dev | sed -n 's/.*Interface //p'"]).stdout.split()
    assert found, "the receiver has no wifi adapter"
    scan = dut.run(["iw", "dev", found[0], "scan"], timeout=60)
    assert f"SSID: {name}" in scan.stdout
