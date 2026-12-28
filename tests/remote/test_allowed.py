# SPDX-License-Identifier: GPL-2.0-or-later
"""A test that calls itself safe cannot change a receiver through one of the modules."""

import pytest

CONFTEST = """
import pytest
from dvb_testfarm.config import Device
from dvb_testfarm.modules.cec import Observer
from dvb_testfarm.modules.console import PretendLine
from dvb_testfarm.modules.ir import Transmitter
from dvb_testfarm.modules.power import Plug
from dvb_testfarm.needs import Impact
from dvb_testfarm.places.base import Result

pytest_plugins = [
    "dvb_testfarm.clock",
    *(f"dvb_testfarm.modules.{name}" for name in ("cec", "console", "ir", "power")),
]

def note(what):
    with open("done.txt", "a") as file:
        file.write(what + "\\n")

class MyObserver(Observer):
    def receive(self): return []
    def transmit(self, frame): note("cec")

class MyTransmitter(Transmitter):
    def transmit(self, key, remote, seconds): note("ir")

class MyLine(PretendLine):
    def send(self, data): note("console")

class MyPlug(Plug):
    def switch(self, on): note("power")
    def is_on(self): return True

class Ssh:
    def ask(self, script, timeout=30): return ""

class Dut:
    receiver = RECEIVER
    device = Device("tv", "receiver", role="free", impact=Impact.DISRUPTIVE)
    offered = {"model.remote.keys": ["KEY_OK"], "settable-clock": True}
    ssh = Ssh()
    def check_allowed(self, action): pass
    def run(self, command):
        if "date -s" in command[2]:
            note("clock")
        return Result(1, "" if "timers" in command[2] else "9 9", "")

@pytest.fixture
def dut(): return Dut()

@pytest.fixture
def cec_observer(): return MyObserver()

@pytest.fixture
def ir_transmitter(): return MyTransmitter()

@pytest.fixture(scope="session")
def console_line(): return MyLine()

@pytest.fixture
def power_plug(): return MyPlug()
"""
ACTIONS = {
    "cec": "cec.send('standby')",
    "ir": "ir.press('ok')",
    "console": "console.send('boot')",
    "power": "power.on()",
    "clock": "clock.set(datetime(2030, 1, 1, tzinfo=UTC))",
}


@pytest.fixture
def run(pytester):
    """Run one test with a module, and return the result and what was really done."""

    def run(name, mark, receiver=True):
        pytester.makeconftest(CONFTEST.replace("RECEIVER", str(receiver)))
        pytester.makepyfile(
            f"""
from datetime import UTC, datetime
import pytest

@pytest.mark.dut({mark})
def test_it(dut, {name}):
    {ACTIONS[name]}
"""
        )
        result = pytester.runpytest_subprocess()
        done = pytester.path / "done.txt"
        return result, set(done.read_text().split()) if done.exists() else set()

    return run


@pytest.mark.parametrize("name", ACTIONS)
@pytest.mark.parametrize("mark", ["impact='safe'", "'receiver'"])
def test_refused(run, name, mark):
    result, done = run(name, mark)

    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines([f"*changes something on a receiver ({name}): say impact=*"])
    assert done == set()


def test_cutting_the_power_is_never_just_reversible(run):
    result, done = run("power", "impact='reversible'")

    result.stdout.fnmatch_lines(['*say impact="disruptive"*'])
    assert done == set()


@pytest.mark.parametrize("name", ACTIONS)
def test_done_when_the_test_says_so(run, name):
    _, done = run(name, "impact='disruptive', does='Changes something'")

    assert done == {name}


@pytest.mark.parametrize("name", ["cec", "ir", "console"])
def test_elsewhere_nothing_changes(run, name):
    result, done = run(name, "impact='safe'", receiver=False)

    result.assert_outcomes(passed=1)
    assert done == {name}
