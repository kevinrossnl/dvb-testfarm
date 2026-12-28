# SPDX-License-Identifier: GPL-2.0-or-later
"""docs/first-run.md can be followed, and its test runs at both kinds of place."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

from dvb_testfarm.config import load_config
from dvb_testfarm.places.base import build_places, load_kinds
from dvb_testfarm.secrets import SecretStore

from .conftest import ADDRESS, ENIGMA2

ROOT = Path(__file__).resolve().parents[2]
GUIDE = (ROOT / "docs/first-run.md").read_text(encoding="utf-8")
EXAMPLE = "examples/test_first_run.py"
MENUS = [f"usr/share/enigma2/{name}.xml" for name in ("menu", "setup", "keymap")]


def blocks(language):
    return re.findall(rf"^ *```{language}\n(.*?)^ *```$", GUIDE, re.MULTILINE | re.DOTALL)


@pytest.fixture
def devices(tmp_path, monkeypatch, receiver, keys):
    """The devices.yaml of the guide, with the files it names in the home directory."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    (tmp_path / ".ssh").mkdir()
    (keys / "login").rename(tmp_path / ".ssh/testfarm")
    (keys / "known_hosts").rename(tmp_path / ".ssh/testfarm-known-hosts")
    (text,) = blocks("yaml")
    path = tmp_path / "devices.yaml"
    path.write_text(text)
    receiver.program("pidof", f"echo {ENIGMA2}")
    for menu in MENUS:
        receiver.file(menu, "<menu><item/></menu>\n")
    return path


def run(devices, *options):
    command = [sys.executable, "-m", "pytest", EXAMPLE, "--dut-config", devices, *options]
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True)


def test_the_example_on_a_receiver(devices, receiver):
    before = receiver.everything()

    done = run(devices, "--dut=test-receiver")

    assert "2 passed" in done.stdout, done.stdout
    assert receiver.everything() == before  # the lock is gone too


def test_the_example_notices_a_broken_menu(devices, receiver):
    receiver.file(MENUS[0], "<menu><item></menu>\n")

    done = run(devices, "--dut=test-receiver")

    assert "1 failed, 1 passed" in done.stdout, done.stdout


def test_without_asking_no_receiver_is_used(devices, receiver, monkeypatch):
    monkeypatch.setenv("PATH", str(Path(receiver.home, "bin")))  # there is no docker here

    done = run(devices, "--dut-repeat=0")

    assert "2 no result" in done.stdout, done.stdout
    assert receiver.calls == []


def test_the_devices_of_the_guide(devices):
    config = load_config(devices)

    assert ADDRESS in devices.read_text()
    assert [device.role for device in config.devices if device.kind == "receiver"] == ["free"]
    build_places(config, load_kinds(config), SecretStore({}))


def test_the_guide_builds_enigma2_once(devices):
    """The guide and the replay use the same build; another one takes minutes more."""
    ours, theirs = load_config(devices), load_config(ROOT / "replays/devices.yaml")
    builds = [
        next(device.settings["builds"] for device in config.devices if device.kind == "pc")
        for config in (ours, theirs)
    ]

    assert builds[0] == builds[1][:1]


def test_the_files_and_options_of_the_guide_exist():
    commands = "\n".join(blocks("sh"))
    files = re.findall(r"\b(?:docs|examples|replays)/[\w./-]+", commands)
    options = set(re.findall(r"--dut[a-z-]*", commands))
    plugin = (ROOT / "src/dvb_testfarm/plugin.py").read_text(encoding="utf-8")

    assert EXAMPLE in files
    assert [name for name in files if not (ROOT / name).exists()] == []
    assert options and [name for name in options if f'"{name}"' not in plugin] == []
