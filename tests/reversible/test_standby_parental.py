# SPDX-License-Identifier: GPL-2.0-or-later
"""Standby and parental control of enigma2, on a receiver that exists in a directory."""

import json
import os
import re
import subprocess
import sys

import pytest

from dvb_testfarm.connect.openwebif import NoAnswer
from dvb_testfarm.needs import Impact, Needs
from dvb_testfarm.places.pc import Enigma2Error
from dvb_testfarm.systems import enigma2 as module

from .conftest import INPUT

CHANNEL = "1:0:19:1:2:3:C00000:0:0:0:"
BOUQUET = '1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.favourites.tv" ORDER BY bouquet'
OWN = """\
config.ParentalControl.configured=True
config.ParentalControl.hideBlacklist=True
config.ParentalControl.servicepin.0=9876
config.misc.startCounter=7
config.usage.setup_level=expert
"""


@pytest.fixture
def round(place, visit):
    def make(impact=Impact.REVERSIBLE):
        one = visit(place(), Needs(impact=impact))
        one.start()
        return one

    return make


def folder(receiver):
    return {
        name: data
        for name, data in receiver.everything().items()
        if name.startswith("etc/enigma2/") and name != "etc/enigma2/settings"
    }


def settings(receiver):
    """What is in the file, without what enigma2 counts itself. It may write another order."""
    lines = (receiver.root / "etc/enigma2/settings").read_text().splitlines()
    return sorted(line for line in lines if "startCounter" not in line)


def parental(receiver):
    return [line for line in settings(receiver) if "ParentalControl" in line]


def test_standby(receiver, round):
    one = round()
    one.place.sleep()
    assert one.place.asleep() is True
    assert (receiver.root / INPUT).read_text() == "aux\n"
    one.place.wake()
    assert one.place.asleep() is False
    one.finish()
    assert one.remarks == []


def test_without_openwebif(round, monkeypatch):
    class Gone:
        def __init__(self, dut, **more):
            pass

        def get(self, path, **arguments):
            raise NoAnswer("nothing listens on port 80")

    one = round()
    with monkeypatch.context() as context:
        context.setattr(module, "OpenWebif", Gone)
        assert one.place.asleep() is None
        with pytest.raises(Enigma2Error, match="does not say whether it is in standby"):
            one.place.sleep()
        with pytest.raises(module.ProgramError, match="nothing listens"):
            one.place.system.wake(one.place)
    one.finish()


def test_parental_control_with_a_test_pin(receiver, round):
    before, own = folder(receiver), settings(receiver)
    one = round()
    dut = one.place
    assert dut.protected() is False
    dut.protect([CHANNEL, BOUQUET])

    assert dut.protected() is True
    assert parental(receiver) == [
        "config.ParentalControl.configured=True",
        "config.ParentalControl.servicepin.0=4711",
    ]
    assert (receiver.root / "etc/enigma2/blacklist").read_text() == f"{CHANNEL}\n{BOUQUET}\n"
    assert "config.usage.setup_level=expert" in settings(receiver)
    assert not (receiver.root / "etc/enigma2/settings.new").exists()
    dut.restart()
    assert dut.protected() is True
    one.finish()

    assert one.remarks == []
    assert settings(receiver) == own
    assert folder(receiver) == before


def test_menus_behind_the_pin(receiver, round):
    one = round()
    one.place.protect([], pin="0042", menus=["plugin_browser"])
    assert parental(receiver) == [
        "config.ParentalControl.config_sections.plugin_browser=True",
        "config.ParentalControl.configured=True",
        "config.ParentalControl.servicepin.0=0042",
        "config.ParentalControl.setuppinactive=True",
    ]
    assert (receiver.root / "etc/enigma2/blacklist").read_text() == ""
    one.finish()


def test_the_parental_control_of_the_owner_comes_back(receiver, round):
    receiver.file("etc/enigma2/settings", OWN)
    receiver.file("etc/enigma2/blacklist", "1:0:1:9:9:9:C00000:0:0:0:\n")
    before, own = folder(receiver), settings(receiver)
    one = round()
    assert one.place.protected() is True
    one.place.protect([CHANNEL])
    assert "9876" not in "".join(settings(receiver))
    assert "hideBlacklist" not in "".join(settings(receiver))
    assert (receiver.root / "etc/enigma2/blacklist").read_text() == f"{CHANNEL}\n"
    one.finish()

    assert one.remarks == []
    assert settings(receiver) == own
    assert folder(receiver) == before


def test_the_next_round_takes_it_off_after_a_round_that_was_cut_off(receiver, round):
    before, own = folder(receiver), settings(receiver)
    receiver.file(INPUT, "aux\n")
    cut_off = round()
    cut_off.place.protect([CHANNEL])
    assert cut_off.place.asleep() is False  # it was started again
    cut_off.place._lock.keeper.stop()  # as when the computer stops: nothing is released
    cut_off.place._round.leave()

    one = round(Impact.SAFE)
    assert settings(receiver) == own
    assert folder(receiver) == before
    assert one.place.protected() is False
    assert one.place.asleep() is True
    one.finish()
    assert any("that is put back now" in remark for remark in one.remarks)


@pytest.mark.parametrize("pin", ["0000", "471", "47110", "abcd", "٤٧١١", 1234], ids=range(6))
def test_not_a_pin(receiver, round, pin):
    one = round()
    with pytest.raises(ValueError, match="four digits"):
        one.place.protect([CHANNEL], pin=pin)
    assert one.place.protected() is False
    one.finish()


@pytest.mark.parametrize(
    ("services", "menus"),
    [(["Some channel"], []), ([f"{CHANNEL}\n{CHANNEL}"], []), ([CHANNEL], ["plugin browser"])],
)
def test_not_a_service_or_a_menu(receiver, round, services, menus):
    one = round()
    with pytest.raises(ValueError, match="not the (reference of a service|name of a menu)"):
        one.place.protect(services, menus=menus)
    assert one.place.protected() is False
    one.finish()


def test_settings_that_cannot_be_written(receiver, round, monkeypatch):
    monkeypatch.setattr(module, "BLACKLIST", "/etc/enigma2/missing/blacklist")
    one = round()
    with pytest.raises(Enigma2Error, match="parental control could not be set"):
        one.place.protect([CHANNEL])
    assert one.place._age()  # enigma2 runs again
    one.finish()
    assert parental(receiver) == ["config.ParentalControl.setuppin=4711"]


# The pin in what comes out

TEST = """
import logging, os, sys
import pytest

@pytest.mark.dut("receiver", impact="reversible")
def test_it(dut, record_property):
    pin = os.environ["PIN_OF_THIS_TEST"]
    dut.protect(["1:0:19:1:2:3:C00000:0:0:0:"], pin=pin)
    found = dut.run(["grep", "servicepin", "/etc/enigma2/settings"]).stdout
    print("stdout", found)
    print("stderr", pin, file=sys.stderr)
    logging.getLogger("x").error("log %s", pin)
    record_property("pin", pin)
    dut.run(["sh", "-c", f"echo 'kernel: Oops: pin {pin}' >>/var/log/messages"])
    assert (found, int(pin)) == ("nothing", [pin])
"""

# The fixtures here do not reach that pytest. It looks more often whether enigma2 runs, and it
# does not wait for OpenWebif: nothing listens there, and nothing will.
IMPATIENT = """
import time
from types import SimpleNamespace
from dvb_testfarm import wait
from dvb_testfarm.connect import openwebif

def sleep(seconds):
    time.sleep(min(seconds, 0.05))

wait.time = SimpleNamespace(monotonic=time.monotonic, sleep=sleep)
openwebif.CALL = openwebif.CALL.replace("time.monotonic() + wait", "time.monotonic()")
"""


@pytest.mark.parametrize("pin", ["4711", "8264"], ids=["usual", "other"])
@pytest.mark.parametrize(
    "options",
    [("-s", "--log-cli-level=DEBUG", "--log-file=log.txt"), ("--showlocals", "-vv", "-rA")],
    ids=["not captured", "captured"],
)
def test_the_pin_does_not_come_out(receiver, place, tmp_path, pin, options):
    device = place().device
    folder = tmp_path / "project"
    folder.mkdir()
    fields = {
        "kind": "receiver",
        "address": device.address,
        "role": "free",
        "impact": "reversible",
        "max_wait": 0,
        "settings": device.settings,
    }
    (folder / "devices.yaml").write_text(json.dumps({"devices": {"test-receiver": fields}}))
    (folder / "test_it.py").write_text(TEST)
    (folder / "conftest.py").write_text(IMPATIENT)
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "--dut-impact=reversible"]
        + ["--junitxml=junit.xml", "--dut-report=out", *options],
        cwd=folder,
        capture_output=True,
        text=True,
        env={**os.environ, "PIN_OF_THIS_TEST": pin},
    )

    assert "1 failed" in done.stdout
    output = {"stdout": done.stdout, "stderr": done.stderr}
    for path in folder.rglob("*"):
        if path.is_file() and path.suffix != ".pyc":
            output[path.relative_to(folder).as_posix()] = path.read_text(errors="replace")
    assert "junit.xml" in output and any(name.startswith("out/") for name in output)
    assert "***" in output["stdout"] and "***" in output["junit.xml"]
    shown = re.compile(rf"(?<!\d){pin}(?!\d)")
    # Not in the message: that would show it after all.
    assert [name for name, text in output.items() if shown.search(text)] == []
