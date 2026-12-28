# SPDX-License-Identifier: GPL-2.0-or-later
"""The real thing: enigma2 in a container. See tests/pc/test_real_docker.py."""

import json
import os
import re
import shutil
import subprocess
import sys
from html import unescape
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
NAME = os.environ.get("DVB_TESTFARM_NAME", "dvb-testfarm-pc")
BASE = "2b14e2b863b707a04fac63de984acb156fd11fde"
FIRST = "4e28aacdcc3c627d607fe587441dc4901105029e"
LAST = "9f5a0de4bed3c8fe7aaf080ebfef345c036acce8"


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")


@pytest.fixture
def run(tmp_path):
    """Return a function that runs a module of Python with the devices of the replays."""
    content = yaml.safe_load((ROOT / "replays/devices.yaml").read_text())
    for name in ("pc", "pc-gles"):
        content["devices"][name]["settings"].update(name=NAME, cpus=min(6, os.cpu_count()))
    devices = tmp_path / "devices.yaml"
    devices.write_text(json.dumps(content))

    def start(module, *words):
        options = [f"--dut-config={devices}", "--dut-impact=reversible"]
        command = [module, *words, *options, f"--dut-report={tmp_path / 'out'}"]
        done = subprocess.run(
            [sys.executable, "-m", *command], cwd=ROOT, capture_output=True, text=True
        )
        print(done.stdout, done.stderr)
        return done

    start.report = tmp_path / "out/report.html"
    return start


def test_a_search_finds_the_commit_that_repaired_a_fault(run):
    # Four versions that differ only in Python, so nothing is built for a step.
    test = "replays/t01_saved_empty_setting.py"
    done = run("dvb_testfarm.search", "6522a410ab..102bb5737b", test)

    assert done.returncode == 0
    assert re.search(r"FOUND  The fault disappeared in\n  102bb5737b", done.stdout)


def test_transparency_before_and_after(run):
    done = run("dvb_testfarm.replay", f"{BASE}..{LAST}", "replays/t22_alpha_test_gles.py")

    assert done.returncode == 0
    assert "32 bits: alpha 0 to 255: 2540 of 5120 pixels differ" in run.report.read_text()


def test_the_first_commit_broke_the_other_pictures(run):
    done = run("dvb_testfarm.replay", FIRST, "replays/t22_alpha_test_gles.py")

    assert done.returncode == 1
    lines = [line for line in done.stdout.splitlines() if line.startswith("NOT PROVEN")]
    assert len(lines) == 3
    assert all("test_scaled_or_palette" in line for line in lines)


KEYS = """
import pytest

@pytest.mark.dut("enigma2.python", impact="reversible")
def test_it(screens, keys):
    screens.open("main menu")
    screens.open("setup", key="Usage")
    keys.play({!r})
"""


def test_keys_are_repeated_from_the_report(run, tmp_path):
    """The text in the report is all that somebody else needs."""

    def report(sequence):
        test = tmp_path / "test_keys.py"
        test.write_text(KEYS.format(sequence))
        assert run("pytest", str(test)).returncode == 0
        text = unescape(run.report.read_text())
        return re.findall(r"exactly these times between the keys, in ms: ([^<\n]+)", text)[0]

    first = report("exit +120 exit +35 exit +400 green")
    assert first == "exit +120 exit +35 exit +400 green"
    assert report(first) == first


def test_a_crash_after_such_keys_is_noticed(run):
    done = run("pytest", "replays/t21_key_closes_screen.py", "-k", "test_such_a_crash")

    assert done.returncode == 0
