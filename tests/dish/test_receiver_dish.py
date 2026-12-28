# SPDX-License-Identifier: GPL-2.0-or-later
"""The program that runs on a receiver, with a driver that pretends: tuner.c and tuner.py."""

import os
import subprocess
import sys
import time
from dataclasses import replace

import pytest

from dvb_testfarm.modules import dish as dish_module
from dvb_testfarm.modules import tables
from dvb_testfarm.modules.dish import Dish, Layout, ReceiverDish
from dvb_testfarm.outcome import NoResult, Reason
from dvb_testfarm.places.base import Result

SERVICES = [tables.Service(1, "News"), tables.Service(2, "Sport")]
DATA = tables.stream(tables.basic(7, 9, SERVICES), 2)
LAYOUT = Layout({"satellites": {"10.0E": {"port": 2}}})


class Dut:
    """Runs the command here, with the driver in front of the C library."""

    def __init__(self, tuners):
        self.tuners, self.timeouts = tuners, []

    def run(self, command, timeout=30):
        self.timeouts.append(timeout)
        assert command[0] == "python3"
        done = subprocess.run(
            [sys.executable, *command[1:]],
            env={**os.environ, "LD_PRELOAD": str(self.tuners.library)},
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return Result(done.returncode, done.stdout, done.stderr)


def broadcast(frequency, polarisation, generation, modulation):
    return {
        "system": "dvb-s",
        "frequency": frequency,
        "polarisation": polarisation,
        "symbol_rate": 22000000,
        "rate": tables.RATE,
        "exactly": [[17, [generation]], [4, [modulation]], [9, [3]]],
    }


@pytest.mark.parametrize(
    ("row", "on_air", "command"),
    [
        (
            (11000000, "h", 2, "8psk"),
            (11000000, "h", 6, 9),
            "e01038f6",
        ),
        (
            (12000000, "v", 1, "qpsk"),
            (12000000, "v", 5, 0),
            "e01038f5",
        ),
    ],
)
def test_tune_and_read(tuners, row, on_air, command):
    tuners.on_air((DATA, broadcast(*on_air)))
    names = ("frequency", "polarisation", "generation", "modulation")
    wanted = {**dict(zip(names, row, strict=True)), "symbol_rate": 22000000, "fec": "3/4"}

    (reception,) = Dish(ReceiverDish(Dut(tuners)), LAYOUT).scan("10.0E", [wanted], seconds=1.5)

    assert reception.found.own_ids == (9, 7)
    assert list(reception.found.tables) == ["nit actual 9", "pat 7", "sdt actual 9:7"]
    assert 0 < reception.lock < 2
    asked = tuners.ask(asked=True)["asked"]
    assert {each["diseqc"] for each in asked if "diseqc" in each} == {command}


def slow(first):
    """A stream in which the NIT comes for the first time after so many seconds."""
    made = tables.basic(7, 9, SERVICES)
    return tables.stream(
        [replace(each, first=first, every=20) if each.pid == tables.NIT else each for each in made],
        20,
    )


def timed_scan(tuners, data, **more):
    tuners.on_air((data, broadcast(11000000, "h", 6, 9)))
    row = {"frequency": 11000000, "polarisation": "h", "symbol_rate": 22000000}
    row |= {"generation": 2, "modulation": "8psk", "fec": "3/4"}
    start = time.monotonic()
    (reception,) = Dish(ReceiverDish(Dut(tuners)), LAYOUT).scan("10.0E", [row], **more)
    return reception.found, time.monotonic() - start


def test_it_waits_for_a_table_that_comes_late(tuners, monkeypatch):
    """Seen on air: a NIT that took more than the 10 seconds of the standard."""
    monkeypatch.setattr(dish_module, "LEAST_SECONDS", 0.5)
    found, took = timed_scan(tuners, slow(2), seconds=15)
    assert "nit actual 9" in found.tables
    assert took < 8


def test_it_does_not_wait_for_ever(tuners, monkeypatch):
    monkeypatch.setattr(dish_module, "LEAST_SECONDS", 0.5)
    found, _ = timed_scan(tuners, slow(19), seconds=2)
    assert list(found.tables) == ["pat 7", "sdt actual 9:7"]


def test_it_waits_for_the_rest_of_a_table(tuners, monkeypatch):
    monkeypatch.setattr(dish_module, "LEAST_SECONDS", 0.5)
    many = [tables.Service(number, f"Channel {number}") for number in range(1, 61)]
    first, *rest = tables.sdt(7, 9, many)
    made = [each for each in tables.basic(7, 9, SERVICES) if each.pid != tables.SDT]
    made += [
        tables.Table(tables.SDT, (first,), 20, first=1),
        tables.Table(tables.SDT, tuple(rest), 20, first=2.5),
    ]
    found, _ = timed_scan(tuners, tables.stream(made, 20), seconds=15)
    assert len(found.tables["sdt actual 9:7"]["services"]) == 60


def test_no_lock(tuners):
    tuners.on_air((DATA, broadcast(11000000, "h", 6, 9)))
    row = {"frequency": 11000000, "polarisation": "v", "symbol_rate": 22000000}
    dish = Dish(ReceiverDish(Dut(tuners)), LAYOUT, lock_limit=0.5)
    (reception,) = dish.scan("10.0E", [row], seconds=1)
    assert (reception.lock, reception.found) == (None, None)


def answer(code, stderr=""):
    class Broken:
        def run(self, command, timeout):
            return Result(code, "", stderr)

    return ReceiverDish(Broken())


def test_a_tuner_that_is_in_use():
    with pytest.raises(NoResult, match="tuner 0 is in use") as caught:
        answer(16).carry_out([])
    assert caught.value.reason is Reason.BUSY


def test_the_program_fails():
    with pytest.raises(NoResult, match="the tuner does not work: no such device"):
        answer(1, "Traceback\nno such device").carry_out([])


def test_there_is_enough_time():
    class Slow:
        def run(self, command, timeout):
            self.timeout = timeout
            return Result(0, "[]", "")

    slow = Slow()
    ReceiverDish(slow).carry_out([{"do": "wait", "seconds": 100}])
    assert slow.timeout > 110
