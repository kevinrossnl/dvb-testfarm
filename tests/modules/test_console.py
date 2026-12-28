# SPDX-License-Identifier: GPL-2.0-or-later
"""The serial console, with a line that only pretends."""

import pytest

from dvb_testfarm.modules import console as module
from dvb_testfarm.modules.console import Console, PretendLine

MODULE = 'pytest_plugins = ["dvb_testfarm.modules.console"]\n'
LINE = (
    MODULE
    + """
from dvb_testfarm.modules.console import PretendLine

class Printed(PretendLine):
    def close(self): print("the line is closed")

@pytest.fixture(scope="session")
def console_line():
    return Printed("loader 1.0\\n", {"boot\\n": "Linux version 4\\n"})
"""
)


def test_wait_and_answer():
    line = PretendLine("loader 1.0\r\nstarting\r\n", {"help\n": "commands: boot\n"})
    console = Console(line)

    assert console.wait_for(r"loader (\S+)")[1] == "1.0"
    console.send("help\n")
    assert console.wait_for("commands: (.*)")[1] == "boot"
    assert line.sent == [b"help\n"]
    assert console.text == "loader 1.0\nstarting\ncommands: boot\n"


def test_every_line_is_found_once():
    line = PretendLine("ready\n")
    console = Console(line)
    console.wait_for("ready")

    with pytest.raises(TimeoutError, match="'ready' on the serial console"):
        console.wait_for("ready", timeout=0.01)
    line.say("ready\n")
    console.wait_for("ready")


def test_damaged_bytes():
    class Damaged(PretendLine):
        def receive(self):
            return b"\xff\x00ok\n"

    assert Console(Damaged()).wait_for("ok")


def test_it_does_not_grow_forever(monkeypatch):
    monkeypatch.setattr(module, "LARGEST", 10)
    line = PretendLine("first\n")
    console = Console(line)
    console.wait_for("first")
    line.say("x" * 20 + "last\n")

    assert console.wait_for("last")
    assert len(console.text) == 10


def test_skipped_without_a_console(farm):
    farm.device("desk")
    farm.run(MODULE + "def test_it(dut, console): pass")

    assert farm.cases["it"].tags == ["skipped"]
    assert "no serial console is connected" in farm.cases["it"].message
    assert "desk prepare" not in farm.journal


def test_all_of_it_is_in_the_report(farm):
    farm.device("desk")
    farm.run(
        LINE
        + """
def test_it(dut, console):
    console.wait_for("loader")
    console.send("boot\\n")
    assert False
""",
        "--dut-report=out",
    )
    report = (farm.path / "out/report.html").read_text()
    assert "Linux version 4" in report  # also what came after the last look
    assert "on the serial console" in report
    assert "the line is closed" in report


def test_a_device_can_forbid_typing(farm):
    farm.device("desk", forbidden=["console"])
    farm.run(LINE + "def test_it(dut, console): console.send('x')")

    assert "desk forbids console" in farm.cases["it"].message
