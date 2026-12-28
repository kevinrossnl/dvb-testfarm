# SPDX-License-Identifier: GPL-2.0-or-later
"""The set of tests for any device, with one command, on a receiver that pretends."""

import re
import subprocess
import sys
from html import unescape
from pathlib import Path

import pytest

from dvb_testfarm.compat import test_device as device_tests
from dvb_testfarm.compat.models import read_models

from .conftest import INFO

ROOT = Path(__file__).resolve().parents[2]
# One kind of shell is enough here; tests/receiver tries both.
one_shell = pytest.mark.parametrize("receiver", ["sh"], indirect=True)
PRIVATE = ("192.0.2.10", "gamma", "somebody", "hunter2", "4711", "favourites")


def run(*options):
    command = [sys.executable, "-m", "dvb_testfarm.compat", *options]
    return subprocess.run(command, capture_output=True, text=True)


def outcome(path="compat.html"):
    """Return what a person reads in the file."""
    text = re.sub(r"<(style|script)>.*?</\1>", "", Path(path).read_text(), flags=re.DOTALL)
    return unescape(re.sub(r"<[^>]+>", " ", text))


def test_the_whole_set_on_a_receiver(solo):
    before = solo.everything()

    done = run("gamma-tv")

    assert done.returncode == 0, done.stdout
    assert "8 passed" in done.stdout
    assert "warning" not in done.stdout
    assert "written:" not in done.stdout  # that folder is gone
    assert solo.everything() == before
    text = outcome()
    assert "vusolo4k (receiver)" in text
    assert "2 x DVB-S2 Example NIM(1234 FBC)" in text
    assert re.search(r"found.kernel\s+3.14.28-1.8", text)
    assert re.search(r"found.python\s+3.13.1", text)
    assert re.search(r"found.video-decoders\s+2", text)


@one_shell
def test_the_outcome_has_nothing_private(solo):
    solo.file("proc/stb/video/videomode", "")  # a failure shows most

    assert run("gamma-tv").returncode == 1

    assert [path.name for path in Path().iterdir() if path.suffix == ".html"] == ["compat.html"]
    raw = Path("compat.html").read_text()
    assert "the drivers have no video mode" in raw
    assert [word for word in PRIVATE if word in raw.lower()] == []
    assert [word for word in (str(Path.cwd()), str(Path.home()), sys.prefix) if word in raw] == []


@one_shell
def test_a_wrong_model_is_noticed(solo):
    solo.configure(model="vuultimo4k")

    done = run("gamma-tv")

    assert done.returncode == 1
    text = outcome()
    assert "devices.yaml says vuultimo4k, the image is for vusolo4k" in text
    assert "display: models says colorlcd800, the image says colorlcd480" in text


@one_shell
def test_an_image_from_another_maker(solo):
    """It has its own names for its own files, but the chip is the same."""
    text = INFO.replace("vu2", "dmm1").replace("3.14.28", "3.14.28-1.8") + "oe='scarthgap'\n"
    solo.file("usr/lib/enigma.info", text)
    assert "1 passed" in run("gamma-tv", "-k", "description").stdout

    solo.file("usr/lib/enigma.info", text.replace("bcm7376", "bcm7252"))
    assert "1 failed" in run("gamma-tv", "-k", "description").stdout


@one_shell
def test_a_model_without_a_description_can_run_the_set(solo):
    solo.file("usr/lib/enigma.info", INFO.replace("vusolo4k", "example4k"))
    solo.configure(model="example4k")

    done = run("gamma-tv")

    assert "7 passed, 1 skipped" in done.stdout, done.stdout
    assert re.search(r"found.model\s+example4k", outcome())


@one_shell
def test_an_image_that_tells_less_is_no_failure(solo):
    solo.file("usr/lib/enigma.info", "machinebuild='vusolo4k'\n")

    assert "2 passed" in run("gamma-tv", "-k", "model or description").stdout


@one_shell
@pytest.mark.parametrize(
    ("path", "text", "failed"),
    [
        ("usr/share/enigma2/keymap.xml", "<keymap>", "test_menus"),
        ("proc/bus/nim_sockets", "NIM Socket 0:\n\tType:\n\tName: N/A\n", "test_tuners"),
    ],
)
def test_a_fault_is_noticed(solo, path, text, failed):
    solo.file(path, text)

    done = run("gamma-tv", "-k", failed)

    assert "1 failed" in done.stdout, done.stdout


@one_shell
def test_missing_drivers_are_noticed(solo):
    solo.drivers(present=False)

    assert "there is no /dev/fb0" in run("gamma-tv", "-k", "test_drivers").stdout


@one_shell
def test_a_receiver_in_use_takes_consent(solo):
    solo.configure(role="in-use")

    assert "8 skipped" in run("gamma-tv").stdout
    assert solo.calls == []
    consent = run("gamma-tv", "--dut-allow-in-use=gamma-tv", "-k", "test_model")
    assert "1 passed" in consent.stdout


@one_shell
def test_another_place_for_the_files(solo, tmp_path):
    done = run("gamma-tv", "--result=mine.html", "--dut-report=all", "-k", "test_model")

    assert done.returncode == 0, done.stdout
    assert Path("mine.html").read_text() == Path("all/public.html").read_text()
    assert Path("all/report.html").is_file()


@one_shell
def test_an_old_outcome_does_not_stay(solo):
    Path("compat.html").write_text("old")

    done = run("another-tv")

    assert done.returncode == 4
    assert "no device another-tv" in done.stderr
    assert not Path("compat.html").exists()


def test_without_a_configuration(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    done = run("gamma-tv")

    assert done.returncode == 2
    assert "there is no devices.yaml" in done.stderr


def test_the_list_of_models():
    lines = run("--models").stdout.splitlines()

    assert len(lines) == len(read_models())
    assert any(line.startswith("ax51 ") and line.endswith("comparable: mutant51") for line in lines)


def test_the_set_only_has_safe_tests():
    source = Path(device_tests.__file__).read_text()

    assert 'pytestmark = pytest.mark.dut(impact="safe")' in source
    assert source.count("impact=") == 1
    assert ".write(" not in source


def test_every_test_and_command_is_explained():
    docs = (ROOT / "docs/compat.md").read_text(encoding="utf-8")
    tests = [name for name in dir(device_tests) if name.startswith("test_")]

    assert tests
    assert [name for name in tests if f"\n| `{name}` |" not in docs] == []
