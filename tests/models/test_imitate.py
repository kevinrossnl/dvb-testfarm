# SPDX-License-Identifier: GPL-2.0-or-later
"""The experiment: enigma2 on the pc that takes itself for another model."""

import ast
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from dvb_testfarm.compat.models import read_models
from dvb_testfarm.config import Device
from dvb_testfarm.imitate import MOUNT, UMOUNT, ImitationPlace, description, files_of, pack
from dvb_testfarm.needs import Need, Needs
from dvb_testfarm.outcome import NoResult

ROOT = Path(__file__).resolve().parents[2]
BASE = (ROOT / "docker/pc/enigma.info").read_text(encoding="utf-8")
BUILD = "f0d43da0b594e17cf28d21ec4783ad75e7c200da"
NAME = os.environ.get("DVB_TESTFARM_NAME", "dvb-testfarm-pc")


def imitation(model=None, **settings):
    return ImitationPlace(
        Device(name="desk", kind="pc-imitation", model=model, settings={"name": NAME, **settings})
    )


def read(text):
    """Read enigma.info like enigma2 does."""
    pairs = (line.split("=", 1) for line in text.splitlines())
    values = {}
    for name, value in pairs:
        try:
            values[name] = ast.literal_eval(value)
        except (SyntaxError, ValueError):
            values[name] = value
    return values


def test_enigma2_reads_the_facts_of_the_model():
    text = description(read_models()["vusolo4k"], BASE)
    values = read(text)

    assert values["machinebuild"] == values["model"] == "vusolo4k"
    assert values["socfamily"] == "bcm7376"
    assert values["ci"] is True
    assert values["kexecmb"] is True
    assert values["distro"] == "openatv"  # the image stays that of the pc
    # enigma2 warns when this is not right.
    content, _, checksum = text.rpartition("checksum=")
    assert checksum.strip() == hashlib.md5(content.encode()).hexdigest()


def test_what_is_unknown_is_not_that_of_the_pc():
    values = read(description(read_models()["vuultimo4k"], BASE))

    assert values["socfamily"] == ""
    assert "nobox" not in values.values()


def test_a_model_without_start_files_gets_no_storage():
    files = files_of(read_models()["mutant51"], BASE)

    assert not [name for name in files if "STARTUP" in name]
    assert 'test -z ""' in files["imitate.sh"]


def test_the_same_files_give_the_same_image():
    files = files_of(read_models()["vusolo4k"], BASE)

    assert pack(files) == pack(dict(reversed(files.items())))
    with tarfile.open(fileobj=io.BytesIO(pack(files))) as archive:
        assert "storage/STARTUP_1" in archive.getnames()


def test_an_imitation_is_not_the_model():
    place = imitation(imitates="vusolo4k")

    assert place.has(Need.parse("imitates=vusolo4k"))
    assert not place.has(Need.parse("model=vusolo4k"))
    assert not place.has(Need.parse("model.family=vusolo4k"))
    assert not place.receiver


@pytest.mark.parametrize(
    ("place", "message"),
    [
        (imitation(imitates="vusolo4k", model="vusolo4k"), "not a real model"),
        (imitation(imitates="another"), "known are .*vusolo4k"),
        (imitation(), "known are .*vusolo4k"),
    ],
)
def test_a_mistake_in_the_settings(place, message):
    with pytest.raises(NoResult, match=message):
        place.prepare(Needs(), "a test")


def test_mounting_copies_and_unmounting_empties(tmp_path):
    names = tmp_path / "mounted"
    for name, text in (("mount", MOUNT), ("umount", UMOUNT)):
        (tmp_path / name).write_text(text.replace("/tmp/mounted", str(names)))
    storage, folder, other = (tmp_path / name for name in ("storage", "folder", "other"))
    for path in (storage, folder, other):
        path.mkdir()
    (storage / "STARTUP").write_text("text")
    (other / "mine").write_text("text")

    def call(*words):
        return subprocess.run(["sh", tmp_path / words[0], *words[1:]], capture_output=True)

    assert call("mount", "-t", "ext4", storage, folder).returncode == 0
    assert (folder / "STARTUP").read_text() == "text"
    assert call("umount", folder).returncode == 0
    assert list(folder.iterdir()) == []
    assert (storage / "STARTUP").exists()
    assert call("umount", other).returncode == 32  # never mounted, so left alone
    assert (other / "mine").exists()
    assert call("mount", tmp_path / "missing", folder).returncode == 32


# The real thing


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


needs_docker = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")


@pytest.fixture
def devices(tmp_path):
    settings = {"name": NAME, "builds": [BUILD], "cpus": min(6, os.cpu_count())}
    solo = {"kind": "pc-imitation", "settings": {**settings, "imitates": "vusolo4k"}}
    path = tmp_path / "devices.yaml"
    path.write_text(
        json.dumps({"devices": {"desk": {"kind": "pc", "settings": settings}, "solo": solo}})
    )
    return path


@needs_docker
def test_enigma2_finds_the_slots_of_the_model(pytester, devices):
    pytester.makepyfile(
        """
import pytest

from dvb_testfarm.wait import wait_until

SHOWN = "result = repr(session.current_dialog['slotlist'].list)"
SCREEN = "from Screens.MultiBootManager import MultiBootManager; session.open(MultiBootManager)"


@pytest.mark.dut("enigma2.python", "imitates=vusolo4k", impact="safe")
def test_slots(dut):
    names = ["machinebuild", "checksumerror", "HasKexecMultiboot", "ChipsetString"]
    source = "from Components.SystemInfo import BoxInfo; result = [*map(BoxInfo.getItem, NAMES)]"
    # The last two are what an imitation cannot do: they come from the kernel and the drivers.
    answer = dut.python(source.replace("NAMES", repr(names)))
    assert answer == ["vusolo4k", False, False, "undefined"]
    dut.python(SCREEN)
    wait_until(lambda: "Example 1.0" in dut.python(SHOWN), 20, "the image in slot 1")
"""
    )

    result = pytester.runpytest_subprocess(f"--dut-config={devices}")

    result.assert_outcomes(passed=1)


@needs_docker
@pytest.mark.parametrize("device", ["desk", "solo"])
def test_the_set_runs_on_the_pc(tmp_path, monkeypatch, devices, device):
    monkeypatch.chdir(tmp_path)

    command = [sys.executable, "-m", "dvb_testfarm.compat", device]
    done = subprocess.run(command, capture_output=True, text=True)

    assert "4 passed, 4 skipped" in done.stdout, done.stdout
    assert "3.13." in Path("compat.html").read_text()  # that of enigma2, not the older one
    assert {"desk": "enigma2 on the pc", "solo": "imitates vusolo4k"}[device] in (
        Path("compat.html").read_text()
    )
