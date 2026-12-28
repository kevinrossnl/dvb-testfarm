# SPDX-License-Identifier: GPL-2.0-or-later
"""What the sweep does from outside: go on after a crash, and give a screen up."""

import json
import types

import pytest

from dvb_testfarm.findings import sweep as module
from dvb_testfarm.findings.sweep import Sweep
from dvb_testfarm.places.pc import Enigma2Error

ERROR = """Traceback (most recent call last):
  File "/usr/lib/enigma2/python/Screens/Some.py", line 7, in keyOk
KeyError: 'one'"""


class Device:
    """An enigma2 that does one key for every question, by the plan of a test."""

    receiver = False
    crash_folders = ()

    def __init__(self, plan):
        self.plan = plan  # what happens at every start
        self.files, self.starts, self.asked = {}, 0, []
        self.ended = ""

    def python(self, source, timeout=60):
        self.asked.append(source.splitlines()[-1])
        if "begin(" not in source:
            return None
        state = json.loads(self.files["state"])
        what = self.plan.pop(0)
        path = state["todo"][0]
        state |= {"at": [path, None, "ok"], "pressed": state["pressed"] + 1}
        if what == "gone":
            self.ended = "139"
            raise Enigma2Error("enigma2 ended with exit code 139")
        if what == "ends":
            self.ended = "139"
        if what == "error":
            line = {"path": path, "row": None, "key": "ok", "error": ERROR}
            self.files["found"] = json.dumps(line)
        if what in ("fine", "error"):
            state["opened"][" > ".join(path)] = "Some"
            state |= {"todo": [], "done": True}
        self.files["state"] = json.dumps(state)

    def run(self, command):
        name = str(command[-1]).rpartition("/")[2]
        if command[0] == "rm":
            self.files.pop(name, None)
        text = self.ended if name == "ended" else self.files.get(name, "")
        return types.SimpleNamespace(code=0, stdout=text)

    def read(self, path):
        return self.files[path.rpartition("/")[2]].encode()

    def write(self, path, data):
        self.files[path.rpartition("/")[2]] = data.decode()

    def stop_enigma2(self): ...

    def start_enigma2(self):
        self.starts += 1
        self.ended = ""


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    clock = iter(range(1_000_000))
    monkeypatch.setattr(
        module, "time", types.SimpleNamespace(sleep=lambda s: None, monotonic=lambda: next(clock))
    )


def test_an_error():
    dut = Device(["error"])

    result = Sweep(dut).run(["setup Usage"], minutes=60)

    ((place, error),) = result.errors.items()
    assert place == ("Screens/Some.py:7 in keyOk", "KeyError: 'one'")
    assert error.ways == [(["setup Usage"], None, "ok")]
    assert result.pressed == 1 and result.unfinished == []
    assert "KeyError: 'one'\n    at Screens/Some.py:7 in keyOk, 1 times" in result.table()


def test_it_goes_on_after_enigma2_ended():
    dut = Device(["ends", "gone", "fine"])

    result = Sweep(dut, after_start="fill()").run(["setup Usage"], minutes=60)

    assert dut.starts == 2 and dut.asked.count("fill()") == 2
    assert result.opened == {"setup Usage": "Some"}
    assert sum(result.ended.values()) == 2


def test_a_screen_that_keeps_ending_enigma2_is_given_up():
    dut = Device(["ends"] * module.STOPS + ["fine"])

    result = Sweep(dut).run(["setup Bad", "setup Good"], minutes=60)

    assert result.given_up == ["setup Bad"]
    assert result.opened == {"setup Good": "Some"}


def test_no_answer():
    dut = Device(["hangs", "fine"])

    result = Sweep(dut).run(["setup Usage"], minutes=60)

    assert len(result.hung) == 1 and dut.starts == 1


def test_never_on_a_receiver():
    dut = Device([])
    dut.receiver = True

    with pytest.raises(ValueError, match="never do that on a receiver"):
        Sweep(dut)
