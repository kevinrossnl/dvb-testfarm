# SPDX-License-Identifier: GPL-2.0-or-later
"""The real thing: screens of enigma2 in a container. See tests/pc/test_real_docker.py."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")

NAME = os.environ.get("DVB_TESTFARM_NAME", "dvb-testfarm-pc")
REPLAYS = {"e9cdbd4f9e": "t02", "a4a2f0a636": "t03", "96151a5c01": "t04"}


@pytest.fixture
def devices(tmp_path):
    """The devices of the replays, with the name of the images this computer uses."""
    content = yaml.safe_load((ROOT / "replays/devices.yaml").read_text())
    content["devices"]["pc"]["settings"].update(name=NAME, cpus=min(6, os.cpu_count()))
    path = tmp_path / "devices.yaml"
    path.write_text(json.dumps(content))
    return path


def test_screens_files_and_crashes(pytester, devices):
    pytester.makepyfile(
        """
import pytest
from dvb_testfarm.crash import Enigma2Crash
from dvb_testfarm.places.pc import Enigma2Error
from dvb_testfarm.screens import WrongScreen

pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")
BOOM = '''
from enigma import eTimer
import __main__

def boom():
    raise ValueError("boom")

__main__.boom = eTimer()
__main__.boom.callback.append(boom)
__main__.boom.start(0, True)
'''

def test_menu(screens):
    menu = screens.open("main menu")
    assert menu.read().title == "Main Menu"
    first = menu.read()
    assert menu.press("down").read().row == first.row + 1
    assert menu.picture().startswith(b"\\x89PNG")
    menu.close()
    assert not menu.is_open()

def test_no_key_to_another_screen(screens):
    menu = screens.open("main menu")
    message = screens.open("message", text="wait")
    with pytest.raises(WrongScreen, match="cannot press DOWN: .* but MessageBox .*wait"):
        menu.press("down")
    message.close()
    assert menu.read().row == 0

def test_a_setting_with_its_value(screens):
    line = screens.open("setup", key="Usage").read().line
    assert len(line) >= 2

def test_crash_that_nobody_notices(dut):
    dut.python(BOOM)

def test_crash_that_is_expected(screens, dut):
    dut.python(BOOM)
    with pytest.raises(Enigma2Crash, match="ValueError: boom"):
        screens.current()
    screens.open("main menu")  # enigma2 goes on

def test_after_a_crash(screens):
    screens.open("main menu")

def test_broken_input_goes_away(screens, files, dut):
    path, strange = "/etc/enigma2/bouquets.tv", b"/etc/enigma2/caf\\xe9.tv"
    screens.current()  # enigma2 makes this file when it starts for the first time
    before = dut.read(path), dut.run(["ls", "-la", "/etc/enigma2/"]).stdout
    with screens.stopped():
        files.cut(path, keep=3)
        files.put(strange, b"text")
        files.damage("/usr/share/enigma2/keymap.xml")
        files.damage("/usr/share/enigma2/keymap.xml")
        assert len(dut.read(path)) == 3
    assert screens.current()  # enigma2 copes, and has written a good file again
    dut.stop_enigma2()
    with pytest.raises(Enigma2Error, match="enigma2 ended"):  # at once, not after a minute
        dut.python("result = 1")
    files.put_back()
    now = dut.read(path), dut.run(["ls", "-la", "/etc/enigma2/"]).stdout
    assert now[0] == before[0]
    assert "caf" not in now[1] and ".dvb-testfarm" not in now[1]
"""
    )

    result = pytester.runpytest_subprocess(
        f"--dut-config={devices}", "--dut-impact=reversible", "-rA"
    )

    result.assert_outcomes(passed=6, failed=1)
    result.stdout.fnmatch_lines(["FAILED *::test_crash_that_nobody_notices*"])


@pytest.mark.parametrize("commit", REPLAYS, ids=REPLAYS.values())
def test_replay(devices, commit):
    (path,) = (ROOT / "replays").glob(f"{REPLAYS[commit]}_*.py")

    result = subprocess.run(
        [sys.executable, "-m", "dvb_testfarm.replay", commit, str(path)]
        + [f"--dut-config={devices}", "--dut-impact=reversible"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout
    assert "Enigma2Crash" in result.stdout  # it fails because of the crash, and nothing else


def test_lists_windows_and_typing(pytester, devices):
    pytester.makepyfile(
        """
import pytest

pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")

WINDOW = '''
import __main__
from Components.Label import Label
from Screens.Screen import Screen

class Corner(Screen):
    skin = \"\"\"<screen name="Corner" position="10,10" size="400,60">
        <widget name="text" position="0,0" size="60,30" font="Regular;24"/></screen>\"\"\"

    def __init__(self, session):
        Screen.__init__(self, session)
        self["text"] = Label("A text that does not fit")

__main__.corner = session.instantiateDialog(Corner)
__main__.corner.show()
'''

def test_the_picture_first(screens):
    picture = screens.main()
    assert picture.name == "InfoBar"
    assert picture.is_open()

def test_every_line(screens):
    setup = screens.open("setup", key="Usage")
    lines = setup.lines()
    view = setup.read()
    assert len(lines) == view.rows > 10
    assert lines[view.row].texts == view.line[:2]
    explained = [line for line in lines if line.value is not None and len(line.help) > 20]
    assert len(explained) > 10

def test_a_window_without_keys(screens, dut):
    assert "Corner" not in [window.name for window in screens.windows()]
    dut.python(WINDOW)
    corner = screens.window("Corner")
    assert corner.texts["text"] == "A text that does not fit"
    assert [found["name"] for found in corner.cut_off] == ["text"]
    assert screens.current().name != "Corner"
    dut.python("import __main__\\n__main__.corner.hide()")
    assert "Corner" not in [window.name for window in screens.windows()]

def test_a_text_and_keys_in_one_step(screens):
    keyboard = screens.open("text input", text="Old ")
    keyboard.type("Name 1")
    assert keyboard.read().texts["text"].startswith("Old Name 1")
    menu = screens.open("main menu")
    assert menu.press("down", "down", at_once=True).read().row == menu.read().row

def test_a_number_in_a_setting(screens, dut):
    dut.python('''
from Components.config import ConfigInteger, ConfigText
from Components.ConfigList import ConfigListScreen
from Screens.Screen import Screen
import __main__

class Numbers(ConfigListScreen, Screen):
    skin = \"\"\"<screen name="Numbers" position="10,10" size="600,200">
        <widget name="config" position="0,0" size="600,200"/></screen>\"\"\"

    def __init__(self, session):
        Screen.__init__(self, session)
        self.port = ConfigInteger(default=0, limits=(0, 65535))
        self.word = ConfigText(default="", fixed_size=False)
        lines = [("Port", self.port, "Where it listens"), ("Word", self.word)]
        ConfigListScreen.__init__(self, lines)
        __main__.numbers = self

session.open(Numbers)
''')
    numbers = screens.current()
    numbers.type("08001")
    numbers.press("down").type("abc")
    port, word = numbers.lines()
    assert (port.text, port.value, port.help) == ("Port", "08001", "Where it listens")
    assert (word.text, word.value, word.help) == ("Word", "abc", "")
"""
    )

    result = pytester.runpytest_subprocess(
        f"--dut-config={devices}", "--dut-impact=reversible", "-rA"
    )

    result.assert_outcomes(passed=5)
