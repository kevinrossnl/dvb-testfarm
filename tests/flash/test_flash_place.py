# SPDX-License-Identifier: GPL-2.0-or-later
"""The place, without Docker."""

import json
import subprocess

import pytest

from dvb_testfarm.config import Device
from dvb_testfarm.modules import flash
from dvb_testfarm.modules.flash import CLOSED, Disk, Flashed, FlashPlace, openings
from dvb_testfarm.needs import Need, Needs
from dvb_testfarm.outcome import NoResult

HOST = {
    "Privileged": False,
    "Devices": [],
    "Binds": None,
    "Mounts": None,
    "CapAdd": None,
    "CapDrop": ["ALL"],
    "NetworkMode": "none",
    "ReadonlyRootfs": True,
    "SecurityOpt": ["no-new-privileges"],
    "PidMode": "",
    "IpcMode": "private",
}


@pytest.mark.parametrize(
    "name, value",
    [
        ("Privileged", True),
        ("Devices", [{"PathOnHost": "/dev/sda"}]),
        ("DeviceCgroupRules", ["b 8:* rwm"]),
        ("DeviceRequests", [{"Driver": "x"}]),
        ("Binds", ["/:/host"]),
        ("Mounts", [{"Type": "bind"}]),
        ("VolumesFrom", ["other"]),
        ("CapAdd", ["SYS_ADMIN"]),
        ("CapDrop", None),
        ("NetworkMode", "bridge"),
        ("ReadonlyRootfs", False),
        ("SecurityOpt", ["no-new-privileges", "seccomp=unconfined"]),
        ("PidMode", "host"),
    ],
)
def test_opening(name, value):
    assert openings(HOST) == []
    assert openings({**HOST, name: value}) == [name]


def test_the_container_is_asked_to_be_closed():
    text = " ".join(CLOSED)

    assert "--cap-drop=ALL" in text and "--network=none" in text and "--read-only" in text
    for opening in ("--privileged", "--device", "--volume", "--mount", "--cap-add"):
        assert opening not in text


def test_an_open_container_is_never_started(monkeypatch):
    calls = []

    def docker(command, *arguments, **options):
        calls.append(command)
        if command == "inspect":
            return json.dumps({**HOST, "Privileged": True}).encode()
        return b"known"

    monkeypatch.setattr(flash, "docker", docker)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("it was started"))
    monkeypatch.setattr(flash, "remove", lambda container: calls.append("rm"))
    place = FlashPlace(Device(name="flash", kind="flash"))

    with pytest.raises(NoResult, match="not closed: Privileged; nothing was started"):
        place.prepare(Needs(), "a test")
    place.release()

    assert calls == ["images", "create", "inspect", "rm"]


def test_needs():
    place = FlashPlace(Device(name="flash", kind="flash"))

    assert not place.receiver
    assert place.has(Need.parse("flash.pretend"))
    assert place.has(Need.parse("ofgwrite.commit=76eefe7^"))
    assert not place.has(Need.parse("ofgwrite.commit=master"))
    assert not place.has(Need.parse("enigma2.commit=76eefe7"))


def test_name_of_a_disk():
    with pytest.raises(ValueError):
        Disk("../sda", ())


def test_device_that_was_chosen():
    output = "Using kernel mtd device: \nUsing /dev/sda2 as kernel device\n"
    flashed = Flashed(0, output, [], False, {})

    assert flashed.device("kernel") == "/dev/sda2"
    assert flashed.device("rootfs") is None
