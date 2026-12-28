# SPDX-License-Identifier: GPL-2.0-or-later
"""The real enigma2, on the pc. Its display is sent on as a cheap source would do.

These tests need Docker. They are skipped without it, and on the machines of CI,
where enigma2 would be built again every time.
"""

import os
import shutil
import subprocess

import pytest


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")

BUILD = "1e628f0827f9645185a5f2a410f7fcb2fcd88729"  # that of replays/t16_tv_stays_on.py
NAME = os.environ.get("DVB_TESTFARM_NAME", "dvb-testfarm-pc")
DEVICES = f"""
devices:
  pc:
    kind: pc
    impact: reversible
    settings: {{name: {NAME}, builds: [{BUILD}], cpus: {min(4, os.cpu_count())}}}
"""
TEST = """
import io

import pytest
from PIL import Image

from dvb_testfarm.modules.capture import PretendSource, Store, find_fit
from dvb_testfarm.wait import wait_until

pytest_plugins = ["dvb_testfarm.modules.capture"]


@pytest.fixture
def capture_source(dut):
    def picture():
        '''1920x1080 with a border, video levels and a lot of compression.'''
        sent = Image.new("RGB", (1920, 1080), (16, 16, 16))
        display = Image.open(io.BytesIO(dut.picture())).convert("RGB")
        display = display.resize((1840, 1036), Image.LANCZOS)
        sent.paste(display.point([round(16 + n * 219 / 255) for n in range(256)] * 3), (40, 22))
        data = io.BytesIO()
        sent.save(data, "jpeg", quality=50)
        return data.getvalue()

    return PretendSource(picture)


@pytest.fixture
def capture_store(tmp_path):
    return Store(tmp_path / "kept")


@pytest.mark.dut("enigma2.python", impact="reversible")
def test_the_main_menu(dut, screens, capture):
    menu = screens.open("main menu")
    screenshot = wait_until(lambda: same_twice(menu.picture), 20, "a menu that stands still")

    look = capture.wait_for("picture")
    assert look.blocky < 0.005, look
    assert look.roughness < 10, look
    assert capture.compare(screenshot)  # the border
    capture.fit = find_fit(capture.take().data, screenshot)
    found = capture.compare(screenshot)
    assert not found, found
    assert "16-235 shown as 0-255" in str(found), found

    menu.press("down")
    found = wait_until(lambda: capture.compare(screenshot), 10, "another line")
    assert 0 < found.areas["all"].count < found.areas["all"].total / 2, found


def same_twice(picture):
    import time

    first = picture()
    time.sleep(1)
    return first if picture() == first else None
"""


def test_the_main_menu(pytester):
    (pytester.path / "devices.yaml").write_text(DEVICES)
    pytester.makepyfile(TEST)

    result = pytester.runpytest_subprocess("--dut-impact=reversible", "--dut-report=out")

    result.assert_outcomes(passed=1)
