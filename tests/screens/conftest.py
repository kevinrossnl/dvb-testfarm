# SPDX-License-Identifier: GPL-2.0-or-later
"""A small enigma2 without Docker: as `dut` in this process, or in a project of its own."""

import json
from pathlib import Path

import pytest

from dvb_testfarm.crash import Watch
from dvb_testfarm.screens import Description, Screens, control
from dvb_testfarm.screens.files import Files

from . import fake_enigma2

MENU = Description(
    "second menu",
    shows=("NewMenu", "Menu"),
    when="dialog.menuID == 'second'",
    opens="session.open(type(session.current_dialog), 'Second', ('a', 'b'), 'second')",
)


class Device:
    name = kind = "fake"

    def __init__(self, logs):
        self.settings = {"logs": str(logs)}


@pytest.fixture
def make(tmp_path, monkeypatch):
    """Return a function that makes `screens`, on the pc or on a receiver."""
    monkeypatch.setattr(control, "SETTLE_LIMIT", 0.01)
    monkeypatch.setattr(control, "OPEN_LIMIT", 0.01)
    logs = tmp_path / "logs"
    logs.mkdir()

    def make_screens(kind=fake_enigma2.FakePlace):
        place = kind(Device(logs))
        place.prepare(None, "a test")
        screens = Screens(place, Watch(place), Files(place))
        screens.describe(MENU)
        return screens

    return make_screens


@pytest.fixture
def fake_screens(make):
    return make()


class Project:
    """Runs pytest in a project of its own, with the small enigma2 as its device."""

    def __init__(self, pytester):
        self.pytester = pytester
        self.logs = pytester.mkdir("logs")
        site = pytester.mkdir("site")
        (site / "small_enigma2.py").write_text(Path(fake_enigma2.__file__).read_text())
        info = site / "small-1.0.dist-info"
        info.mkdir()
        (info / "METADATA").write_text("Metadata-Version: 2.1\nName: small\nVersion: 1.0\n")
        (info / "entry_points.txt").write_text(
            "[dvb_testfarm.places]\n"
            "fake = small_enigma2:FakePlace\ntv = small_enigma2:FakeReceiver\n"
        )
        pytester._monkeypatch.setenv("PYTHONPATH", str(site))
        pytester._monkeypatch.setenv("COLUMNS", "300")  # do not cut off the summary

    def run(self, test, *options, kind="fake"):
        device = {
            "kind": kind,
            "role": "free",
            "impact": "reversible",
            "settings": {"logs": str(self.logs)},
        }
        (self.pytester.path / "devices.yaml").write_text(
            json.dumps({"enable": ["fake", "tv"], "devices": {"one": device}})
        )
        self.pytester.makepyfile(
            "import pytest\nfrom dvb_testfarm.crash import Enigma2Crash\n" + test
        )
        return self.pytester.runpytest_subprocess(
            "--dut-repeat=0", "--dut-impact=reversible", "-rs", *options
        )


@pytest.fixture
def project(pytester):
    return Project(pytester)
