# SPDX-License-Identifier: GPL-2.0-or-later
"""The real thing: OpenWebif in enigma2 for the pc, in a container.

These tests need Docker. They are skipped without it, and on the machines of CI,
where enigma2 would be built again every time.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")

NAME = os.environ.get("DVB_TESTFARM_NAME", "dvb-testfarm-pc")
DEVICES = f"""
devices:
  pc:
    kind: pc
    impact: reversible
    settings:
      name: {NAME}
      builds: [2801f1a328af7bc9b431dab30a2058bc0e41bc4b]
      cpus: {min(6, os.cpu_count())}
"""


@pytest.fixture
def devices(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(DEVICES)
    return path


def test_calls(pytester, devices):
    pytester.makepyfile(
        """
import pytest
from dvb_testfarm.connect.openwebif import OpenWebif

@pytest.mark.dut("openwebif", impact="safe")
def test_answers(dut):
    web = OpenWebif(dut)
    about = web.get("/api/about")
    assert about.status == 200
    assert about.json()["info"]["model"] == "PC"
    # A page that Cheetah makes, in XML and in HTML.
    assert "<e2distroversion>openatv</e2distroversion>" in web.get("/web/about").text
    assert "<title>" in web.get("/").text
    assert web.get("/web/nothing").status == 404

def test_only_when_asked(dut):
    assert dut.run(["ls", "/usr/lib/enigma2/python/Plugins/Extensions/OpenWebif"]).code != 0
"""
    )

    result = pytester.runpytest_subprocess(f"--dut-config={devices}")

    result.assert_outcomes(passed=2)


@pytest.mark.parametrize(
    ("commit", "file", "before", "after", "fault"),
    [
        (
            "14d72bec",
            "t05_empty_value_openwebif.py",
            "df3b3480279e",
            "14d72beca12e",
            r"::test_empty_value\[(updateconfig|saveconfig)\]",
        ),
        (
            "1153108c",
            "t06_typed_percent_sign.py",
            "006598eb2b3e",
            "1153108c97e5",
            "::test_percent_sign_with_a_number",
        ),
    ],
)
def test_replay(devices, commit, file, before, after, fault):
    result = subprocess.run(
        [sys.executable, "-m", "dvb_testfarm.replay", f"openwebif.commit={commit}"]
        + [f"replays/{file}", f"--dut-config={devices}", "--dut-impact=reversible"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout
    assert re.search(rf"{fault} +failed at {before} +passed at {after}", result.stdout)
    assert re.search(rf"\(control\) +passed at {before} +passed at {after}", result.stdout)
