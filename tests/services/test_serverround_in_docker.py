# SPDX-License-Identifier: GPL-2.0-or-later
"""The round of servers with the real ones, in Docker. Skipped without it, and in CI."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

EXAMPLE = Path(__file__).resolve().parents[2] / "examples/servers/lists"


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")


def run(folder, *words, path):
    command = [sys.executable, "-m", "dvb_testfarm.serverround", str(folder), *words]
    done = subprocess.run([*command, "--json", str(path)], capture_output=True, text=True)
    print(done.stdout, done.stderr)
    found = {(each["client"], each["check"]): each for each in json.loads(path.read_text())}
    return done.returncode, found


def test_the_example(tmp_path):
    code, found = run(EXAMPLE, "--signal", path=tmp_path / "round.json")
    assert {name: each["outcome"] for name, each in found.items()} == {
        ("tvheadend", "lists"): "passed",
        ("tvheadend", "signal"): "passed",
        ("tvheadend", "kodi"): "passed",
        ("vdr", "lists"): "passed",
        ("vdr", "signal"): "passed",
    }
    assert code == 0


def test_a_list_that_is_wrong_for_one_client(tmp_path):
    folder = tmp_path / "lists"
    shutil.copytree(EXAMPLE, folder)
    path = next((folder / "vdr").rglob("*.conf"))
    path.write_text(path.read_text() + "nonsense\n")

    code, found = run(folder, path=tmp_path / "round.json")

    assert code == 1
    assert found["tvheadend", "lists"]["outcome"] == "passed"
    assert found["vdr", "lists"]["outcome"] == "failed"
    assert "nonsense" in found["vdr", "lists"]["detail"]
