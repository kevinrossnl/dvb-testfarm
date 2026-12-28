# SPDX-License-Identifier: GPL-2.0-or-later
"""One test on every variant, with the outcomes next to each other."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1] / "core/conftest.py"

TEST = """
import pytest
pytestmark = pytest.mark.dut("enigma2.commit=0123abc", impact="safe")

@pytest.mark.parametrize("key", ["ok", "exit"])
def test_key(dut, key):
    if dut.properties()["enigma2.variant"] == "openpli" and key == "ok":
        raise KeyError("menu")

@pytest.mark.dut("a.tuner")
def test_with_a_tuner(dut): ...

def test_without_device(): ...
"""


@pytest.fixture
def run(pytester):
    spec = importlib.util.spec_from_file_location("core_conftest", CORE)
    core = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(core)
    farm = core.Farm(pytester)

    def start(test, *variants):
        for name in variants:
            script = {"properties": {"enigma2.variant": name}, "versions": {"commit": name * 5}}
            farm.device(name, script=script)
        (pytester.path / "test_it.py").write_text(test)
        command = [sys.executable, "-m", "dvb_testfarm.findings.variants", "test_it.py"]
        return subprocess.run([*command, "-q"], capture_output=True, text=True, timeout=120)

    return start


def test_table(run):
    done = run(TEST, "openatv", "openpli", "openvix")

    lines = [line.split() for line in done.stdout.splitlines()]
    assert ["test_it.py::test_key[ok]", "passed", "failed", "passed"] in lines, done.stdout
    assert ["test_it.py::test_key[exit]", "passed", "passed", "passed"] in lines
    assert ["test_it.py::test_with_a_tuner", "skipped", "skipped", "skipped"] in lines
    # The commit in the test does not count: every device has its own.
    assert "openatv openatvopena" in done.stdout
    assert "test_key[ok], failed on openpli:\n  KeyError: 'menu'" in done.stdout
    assert done.returncode == 1


def test_all_is_well(run):
    done = run("def test_one(dut): ...", "openatv", "openpli", "openvix")

    assert done.returncode == 0, done.stdout


def test_a_variant_without_a_device(run):
    done = run("def test_one(dut): ...", "openatv")

    assert "passed" in done.stdout and "skipped on openpli" in done.stdout
    assert done.returncode == 0


def test_nothing_with_a_device_is_no_success(run):
    assert run("def test_one(): ...", "openatv").returncode == 1


def test_help():
    command = [sys.executable, "-m", "dvb_testfarm.findings.variants"]
    assert subprocess.run([*command, "--help"], capture_output=True).returncode == 0
    assert subprocess.run(command, capture_output=True).returncode == 4
