# SPDX-License-Identifier: GPL-2.0-or-later
"""The program that takes the place of a slow one, run by a real shell."""

import subprocess
import time
from pathlib import Path

import pytest

from dvb_testfarm.late import SlowProgram
from dvb_testfarm.places.base import Result
from dvb_testfarm.wait import wait_until


class Dut:
    """This computer."""

    def run(self, command, timeout=30):
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return Result(done.returncode, done.stdout, done.stderr)

    def write(self, path, data):
        Path(path).write_bytes(data)


class Files:
    def put(self, path, data):
        Path(path).write_bytes(data)


@pytest.fixture
def program(tmp_path):
    slow = SlowProgram(Dut(), Files(), str(tmp_path / "scan tool"))
    yield slow
    subprocess.run(["rm", "-rf", slow.folder], check=True)


@pytest.fixture
def start(program):
    """Do what enigma2 does: start the program, and take the exit code when it ends."""
    started = []

    def begin(*words):
        process = subprocess.Popen([program.path, *words], stdout=subprocess.PIPE, text=True)
        started.append(process)
        return process

    yield begin
    for process in started:
        process.kill()
        process.communicate()


def ended(process):
    """Tell whether a program has ended, without taking its exit code."""
    state = Path(f"/proc/{process.pid}/stat").read_text().rpartition(")")[2].split()[0]
    return state == "Z"


def test_waits_until_the_test_answers(program, start):
    process = start("wlan0", "scan all")
    search = program.wait_for_start()

    assert search.words == "wlan0 scan all"
    assert search.is_running()
    assert process.poll() is None

    with pytest.raises(TimeoutError, match="to notice"):  # nobody took the exit code yet
        search.answer("two\nlines 'and' $HOME\n", code=3, timeout=1)

    assert process.communicate(timeout=10)[0] == "two\nlines 'and' $HOME\n"
    assert process.returncode == 3
    assert not search.is_running()


def test_answer_returns_after_the_exit_code_was_taken(program, start, monkeypatch):
    process = start()
    search = program.wait_for_start()
    run = program.dut.run

    def run_and_take(command, timeout=30):
        if "stat" in command[-1] and ended_or_gone(process):
            process.wait(10)
        return run(command, timeout)

    monkeypatch.setattr(program.dut, "run", run_and_take, raising=False)

    search.answer("done")

    assert process.returncode == 0


def ended_or_gone(process):
    return process.returncode is not None or ended(process)


def test_every_start_is_one_of_its_own(program, start):
    first = start("first")
    one = program.wait_for_start()
    start("second")
    two = program.wait_for_start()

    assert (one.words, two.words) == ("first", "second")
    first.kill()
    wait_until(lambda: ended(first), 10, "the end of the first one", interval=0.01)
    assert not one.is_running()
    assert two.is_running()


def test_a_stopped_program_cannot_answer(program, start):
    process = start()
    search = program.wait_for_start()
    process.kill()
    process.wait(10)

    with pytest.raises(RuntimeError, match="was stopped already"):
        search.answer("too late")


def test_says_which_start_did_not_come(program):
    before = time.monotonic()

    with pytest.raises(TimeoutError, match=r"to start .*scan tool, for the 1\. time"):
        program.wait_for_start(timeout=0.3)

    assert time.monotonic() - before >= 0.3
