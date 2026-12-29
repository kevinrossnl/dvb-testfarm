# SPDX-License-Identifier: GPL-2.0-or-later
"""The service `https`: the server itself, and what a test says to it."""

import http.client
import json
import re
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from dvb_testfarm.places.base import Result
from dvb_testfarm.services import Services
from dvb_testfarm.wait import wait_until

NAME = "raw.example.com"
LIST = f"{NAME}/lists/all.xml"
DATA = b"<list/>" * 100


# The server is a process of its own, as in its container. In one process, the threads of
# its connections go on after a test, next to the client and the next server, and all of
# them use OpenSSL. A whole run ended here once with a segmentation fault.
SERVER = """
import os, pathlib, sys, threading
threading.Thread(target=lambda: os._exit(len(sys.stdin.read())), daemon=True).start()
sys.path.insert(0, sys.argv[1])
import https
home = pathlib.Path(sys.argv[2])
https.FAULTS, https.COUNTS = home / "FAULTS.json", home / "COUNTS.json"
class Server(https.Server):
    def __init__(self, address, handler):
        super().__init__(("127.0.0.1", 0), handler)
        print("port", self.server_address[1], flush=True)
https.Server = Server
https.main(home / "files", 0, home / "keys")
"""


@pytest.fixture
def site(tmp_path, monkeypatch):
    """The server, on a free port of this computer."""
    if not shutil.which("openssl"):
        pytest.skip("needs openssl")
    import https

    monkeypatch.setattr(https, "KEYS", tmp_path / "keys")
    files = tmp_path / "files"
    for name in (LIST, "other.example.org/x"):
        (files / name).parent.mkdir(parents=True)
        (files / name).write_bytes(DATA)
    https.prepare({}, files)
    command = [sys.executable, "-c", SERVER, str(Path(https.__file__).parent), str(tmp_path)]
    log = (tmp_path / "log").open("wb+")
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT)

    def port():
        if process.poll() is not None:
            pytest.fail(f"the server ended: {(tmp_path / 'log').read_text()}")
        return re.search(r"^port (\d+)\n", (tmp_path / "log").read_text(), re.MULTILINE)

    try:
        address = "127.0.0.1", int(wait_until(port, 60, "the server", interval=0.05)[1])
        yield make_site(tmp_path, address)
        assert process.poll() is None, (tmp_path / "log").read_text()
    finally:
        process.kill()
        process.communicate()
        log.close()


def make_site(tmp_path, server):
    trusted = ssl.create_default_context(cafile=tmp_path / "keys/authority.pem")
    trusted.minimum_version = ssl.TLSVersion.TLSv1_2

    def get(address, limit=20, context=trusted):
        host, _, path = address.partition("/")
        client = http.client.HTTPSConnection(host, context=context)
        client.sock = context.wrap_socket(
            socket.create_connection(server, limit), server_hostname=host
        )
        client.request("GET", f"/{path}")
        answer = client.getresponse()
        return answer.status, answer.read(), dict(answer.getheaders())

    def fail(**faults):
        (tmp_path / "FAULTS.json").write_text(json.dumps(faults))

    return SimpleNamespace(get=get, fail=fail, keys=tmp_path / "keys")


def fault(how, times=None, id=1):
    return {"how": how, "times": times, "id": id}


def test_files_under_their_own_names(site):
    assert site.get(LIST)[:2] == (200, DATA)
    assert site.get(f"{LIST}?token=x")[:2] == (200, DATA)
    assert site.get("other.example.org/x")[0] == 200
    assert site.get(f"{NAME}/x")[0] == 404
    assert site.get(f"{NAME}/../../keys/site.key")[0] == 404


def test_no_thread_uses_openssl_here(site):
    before = threading.active_count()
    for _ in range(3):
        site.get(LIST)
    assert threading.active_count() == before


def test_only_with_the_certificate_and_only_for_these_names(site):
    with pytest.raises(ssl.SSLCertVerificationError):
        site.get(LIST, context=ssl.create_default_context())
    with pytest.raises(ssl.SSLCertVerificationError, match="Hostname mismatch"):
        site.get("evil.example.com/x")
    assert not (site.keys / "authority.key").exists()


def test_a_status(site):
    site.fail(**{LIST: fault(429), "other.example.org": fault(500)})

    status, _, headers = site.get(LIST)
    assert (status, headers["Retry-After"]) == (429, "1")
    assert site.get("other.example.org/x")[0] == 500
    assert site.get(f"{NAME}/lists")[0] == 404  # not below that address


def test_the_longest_address_counts(site):
    site.fail(**{NAME: fault(500), f"{NAME}/lists": fault(404, id=2)})

    assert site.get(LIST)[0] == 404
    assert site.get(f"{NAME}/listsx")[0] == 500


def test_a_number_of_times(site):
    site.fail(**{LIST: fault(503, times=2)})
    assert [site.get(LIST)[0] for _ in range(3)] == [503, 503, 200]

    site.fail(**{LIST: fault(503, times=1, id=2)})
    assert [site.get(LIST)[0] for _ in range(2)] == [503, 200]


def test_cut_off(site):
    site.fail(**{LIST: fault("cut off")})

    with pytest.raises((http.client.IncompleteRead, ssl.SSLEOFError)) as error:
        site.get(LIST)
    if error.type is http.client.IncompleteRead:
        assert error.value.partial == DATA[: len(DATA) // 2]


def test_silent(site):
    site.fail(**{LIST: fault("silent")})

    began = time.monotonic()
    with pytest.raises(TimeoutError):
        site.get(LIST, limit=1)
    assert time.monotonic() - began >= 1
    assert site.get("other.example.org/x")[0] == 200  # nobody else waits


# What a test says


class Device:
    container = "the-device"

    def __init__(self, code=0):
        self.code, self.commands = code, []

    def run(self, command):
        self.commands.append(command)
        return Result(self.code, "", "first\nthe reason\n")


@pytest.fixture
def farm(docker, monkeypatch):
    farm = Services("example")
    written = []

    def execute(container, command, timeout=0, input=None):
        if input is not None:
            written.append(json.loads(input))
        return SimpleNamespace(returncode=0, stdout=command[-1][-4:].encode(), stderr=b"")

    monkeypatch.setattr("dvb_testfarm.services.container.Container.execute", execute)
    farm.written = written
    yield farm
    farm.stop()


def test_the_device_gets_the_names_and_the_certificate(farm):
    device = Device()

    service = farm.start("https", files={LIST: DATA, "a.example.com/x": b""}, beside=device)

    ((_, _, _, certificate, number, *names),) = device.commands
    assert (certificate, number, names) == (".pem", "hash", ["a.example.com", NAME])
    assert service.url == "https://a.example.com"


def test_faults(farm):
    service = farm.start("https", files={LIST: DATA}, beside=Device())

    service.fail(f"https://{LIST}", 429, times=2)
    service.fail(NAME)
    service.repair(LIST)
    service.repair()

    assert farm.written[1] == {LIST: fault(429, times=2), NAME: fault("cut off", id=2)}
    assert farm.written[2:] == [{NAME: fault("cut off", id=2)}, {}]
    for mistake, message in (
        (lambda: service.fail("other.example.com/x"), "is not on one of the sites"),
        (lambda: service.fail(LIST, "slowly"), "cut off, silent, or a status"),
        (lambda: service.fail(LIST, 200), "a status from 400 to 599"),
        (lambda: service.repair(LIST), "nothing is wrong"),
    ):
        with pytest.raises(ValueError, match=message):
            mistake()


def test_where_it_does_not_work(farm, docker):
    from dvb_testfarm.outcome import NoResult

    with pytest.raises(pytest.skip.Exception, match="not on a receiver"):
        farm.start("https", files={LIST: DATA}, beside=SimpleNamespace(receiver=True))
    with pytest.raises(ValueError, match="needs beside=dut"):
        farm.start("https", files={LIST: DATA})
    with pytest.raises(ValueError, match="without https://"):
        farm.start("https", files={"https://raw.example.com/x": b""}, beside=Device())
    with pytest.raises(ValueError, match="needs files"):
        farm.start("https", beside=Device())
    assert docker.containers == []
    with pytest.raises(NoResult, match="the certificate: the reason"):
        farm.start("https", files={LIST: DATA}, beside=Device(code=1))
