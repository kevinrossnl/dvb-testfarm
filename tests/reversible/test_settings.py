# SPDX-License-Identifier: GPL-2.0-or-later
"""One setting, through three connections."""

import json
import urllib.parse

import pytest

from dvb_testfarm import settings as module
from dvb_testfarm.connect.openwebif import Answer
from dvb_testfarm.needs import Impact, Need, Needs
from dvb_testfarm.places.base import Result
from dvb_testfarm.settings import Settings

LEVEL = "config.usage.setup_level"


@pytest.fixture
def dut(place, visit):
    needs = Needs(must=(Need.parse("enigma2.python"),), impact=Impact.REVERSIBLE)
    one = visit(place(), needs)
    one.start()
    yield one.place
    one.finish()


@pytest.mark.parametrize("via", ["ssh", "helper"])
def test_it_stays_after_a_restart(dut, receiver, via):
    settings = Settings(dut, via)
    assert settings.get(LEVEL) == "expert"
    assert settings.get("config.usage.setup") is None

    settings.set(LEVEL, "it's 100% \\ $HOME")
    dut.restart()

    assert settings.get(LEVEL) == "it's 100% \\ $HOME"
    assert "password=hunter2secret" in (receiver.root / "etc/enigma2/settings").read_text()


def test_openwebif(monkeypatch):
    """The real OpenWebif is in examples/test_reversible.py; here what is asked."""
    asked = []

    class Fake:
        def __init__(self, dut):
            pass

        def get(self, path):
            asked.append(path)

        def post(self, path, **arguments):
            asked.append((path, urllib.parse.urlencode(arguments)))
            return Answer(200, {}, json.dumps({"result": arguments["value"] != "bad"}).encode())

    class Dut:
        code, value = 0, '"simple"'

        def run(self, command, timeout):
            assert json.loads(command[-1])[0] == LEVEL
            return Result(self.code, self.value, "")

    monkeypatch.setattr(module, "OpenWebif", Fake)
    settings = Settings(Dut(), "openwebif")
    settings.set(LEVEL, "simple")
    assert settings.get(LEVEL) == "simple"
    assert asked[0] == ("/api/saveconfig", f"key={LEVEL}&value=simple")
    with pytest.raises(OSError, match="did not save"):
        settings.set(LEVEL, "bad")
    Dut.code = 3
    with pytest.raises(PermissionError):
        settings.get(LEVEL)


@pytest.mark.parametrize("via", ["ssh", "helper", "openwebif"])
def test_secrets_are_refused(via):
    settings = Settings(None, via)  # the device is not even asked
    with pytest.raises(PermissionError):
        settings.get("config.plugins.example.password")
    with pytest.raises(PermissionError):
        settings.set("config.plugins.example.url", "http://a:b@example.com/")


@pytest.mark.parametrize("name", ["usage.x", "config", "config.a=b", "config.a.*", "config.a;b"])
def test_not_a_setting(name):
    with pytest.raises(ValueError, match="not the name"):
        Settings(None).get(name)


def test_not_a_value_or_a_way():
    with pytest.raises(ValueError, match="one line"):
        Settings(None).set(LEVEL, "a\nb")
    with pytest.raises(ValueError, match="known: ssh, helper, openwebif"):
        Settings(None, "telepathy")
