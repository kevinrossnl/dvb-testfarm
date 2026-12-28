# SPDX-License-Identifier: GPL-2.0-or-later
"""The real thing: what is the same on the pc and in the image of a receiver."""

import os

import pytest
import yaml
from pc.test_real_docker import docker_works

from .test_real_plugin import IMAGE, KINDS

pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")

RESTART = """
import pytest

pytestmark = pytest.mark.dut("enigma2.restart", "enigma2.python", impact="reversible")

SET = '''
from Components.config import ConfigText, config
config.misc.example = ConfigText(default="")
config.misc.example.value = "kept"
config.misc.example.save()
'''
LINE = b"config.misc.example=kept"
NUMBER = "import os; result = os.getpid()"

def test_settings_are_kept(dut):
    dut.python(SET)
    first = dut.python(NUMBER)
    assert LINE not in dut.read("/etc/enigma2/settings")
    dut.restart()
    assert LINE in dut.read("/etc/enigma2/settings")
    assert dut.python(NUMBER) != first
    dut.restart()
    assert LINE in dut.read("/etc/enigma2/settings")

def test_the_other_calls_do_not_save(dut):
    dut.python(SET)
    first = dut.python(NUMBER)
    dut.stop_enigma2()
    assert LINE not in dut.read("/etc/enigma2/settings")
    dut.start_enigma2()
    assert dut.python(NUMBER) != first

def test_after_a_crash(dut):
    with pytest.raises(Exception, match="enigma2 ended with exit code 7"):
        dut.python("import os; os._exit(7)")
    dut.restart()
    assert dut.python("result = 1") == 1
"""


HTTPS = """
import pytest

from dvb_testfarm.wait import wait_until

pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")

NAME = "raw.example.com"
LIST = f"{NAME}/lists/all.xml"
DATA = b"<list/>" * 1000
OTHERS = {f"{NAME}/other.xml": b"other", "api.example.org/x": b"x"}

ASK = '''
import urllib.error, urllib.request

try:
    with urllib.request.urlopen("https://ADDRESS", timeout=5) as answer:
        result = [answer.status, len(answer.read())]
except urllib.error.HTTPError as error:
    result = [error.code, error.headers.get("Retry-After")]
except Exception as error:
    result = [type(error).__name__, str(error)]
'''

# What many plugins use. It has a way of its own to find out who can be trusted.
TWISTED = '''
from twisted.internet import reactor
from twisted.web.client import Agent, readBody

session.answers = []
answer = Agent(reactor).request(b"GET", b"https://ADDRESS")
answer.addCallback(readBody).addCallbacks(len, str).addBoth(session.answers.append)
'''

def test_it(dut, services):
    sites = services.start("https", files={LIST: DATA, **OTHERS}, beside=dut)

    def ask(address):
        return dut.python(ASK.replace("ADDRESS", address))

    assert ask(LIST) == [200, len(DATA)]
    assert ask("api.example.org/x") == [200, 1]
    assert ask(f"{NAME}/none") == [404, None]

    sites.fail(LIST, 429, times=1)
    assert [ask(LIST), ask(LIST)] == [[429, "1"], [200, len(DATA)]]
    sites.fail(LIST, "cut off")
    assert ask(LIST)[0] in ("IncompleteRead", "SSLEOFError")
    sites.fail(LIST, "silent")
    assert "timed out" in ask(LIST)[1]
    assert ask(f"{NAME}/other.xml") == [200, 5]
    sites.repair()
    assert ask(LIST) == [200, len(DATA)]
    with sites.away():
        assert "refused" in ask(LIST)[1]
    assert ask(LIST) == [200, len(DATA)]
    assert f"GET {LIST} 429" in sites.log()

def test_twisted(dut, services):
    services.start("https", files={LIST: DATA}, beside=dut)
    dut.python(TWISTED.replace("ADDRESS", LIST))
    wait_until(lambda: dut.python("result = session.answers"), 20, "the answer")
    assert dut.python("result = session.answers") == [len(DATA)]

def test_the_next_device_does_not_know_it(dut):
    assert NAME not in dut.read("/etc/hosts").decode()
"""


FULL = """
import pytest

pytestmark = pytest.mark.dut("enigma2.restart", "enigma2.python", impact="reversible")

WRITE = '''
result = None
try:
    with open("/etc/enigma2/example", "wb") as file:
        file.write(bytes(100_000))
except OSError as error:
    result = error.strerror
'''

def test_it(dut, full_disk):
    before = dut.read("/etc/enigma2/settings")
    disk = full_disk("/etc/enigma2", 40)
    assert dut.read("/etc/enigma2/settings") == before
    assert dut.python(WRITE) == "No space left on device"
    assert disk.free(200) == 200
    assert dut.python(WRITE) is None
    dut.restart()
    assert b"config.misc.firstrun=false" in dut.read("/etc/enigma2/settings")
"""


@pytest.fixture(params=KINDS)
def run(request, pytester):
    """Run a test at both kinds of places."""
    kind = request.param
    if kind == "image" and not IMAGE:
        pytest.skip("DVB_TESTFARM_IMAGE does not name an image")
    settings = {**KINDS[kind], "cpus": min(2, os.cpu_count())}
    device = {"kind": kind, "impact": "reversible", "settings": settings}
    (pytester.path / "devices.yaml").write_text(yaml.safe_dump({"devices": {"one": device}}))

    def run(test):
        pytester.makepyfile(test)
        services = os.environ.get("DVB_TESTFARM_SERVICES_NAME", "dvb-testfarm-services")
        return pytester.runpytest_subprocess(
            "--dut-impact=reversible", f"--services-name={services}"
        )

    return run


def test_restart(run):
    run(RESTART).assert_outcomes(passed=3)


def test_https(run):
    run(HTTPS).assert_outcomes(passed=3)


def test_full_disk(run):
    run(FULL).assert_outcomes(passed=1)
