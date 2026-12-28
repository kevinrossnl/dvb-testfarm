# SPDX-License-Identifier: GPL-2.0-or-later
"""Read the tables of more than one satellite, behind a switch or with a motor.

docs/si.md explains it. This module is off until a conftest.py or a test file turns it on:

    pytest_plugins = ["dvb_testfarm.modules.dish"]

Then a test can use the fixture `dish`. Which satellites there are and how to get to them, is
in `dish.yaml`, next to devices.yaml. What controls the tuner is a DishControl. Which one, is up
to the fixture `dish_control`; without one the test is skipped. `ReceiverDish` uses a tuner of
the receiver, and `PretendDish` needs nothing at all.

A motor does not say where it is. So a dish that was turned always goes home after the test, and
then the transponder of `motor.check` must be there, with the right numbers. If it is not, the
test has no result.
"""

import json
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

from .. import allowed, reception, si
from ..config import Loader
from ..outcome import NoResult, Reason
from ..report import evidence
from . import diseqc
from .stream import (
    FEC,
    FEC_AUTO,
    FECS,
    GENERATION,
    GENERATIONS,
    MODULATION,
    MODULATION_AUTO,
    MODULATIONS,
    PLS,
    STREAM,
)

ACTION = "dish-motor"  # for `forbidden` in devices.yaml
FILE = "dish.yaml"
FREQUENCY, INVERSION, SYMBOL_RATE, PILOT, ROLLOFF = 3, 6, 8, 12, 13  # as in stream.py
LOWEST, HIGHEST = 950_000, 2_150_000  # kHz, what comes down the cable
UNIVERSAL = {"low": 9750, "high": 10600, "above": 11700}  # MHz
TURNS = ("stored", "angle", "calculated")
LEAST_SECONDS = 11  # a NIT should come at least every 10 seconds
READ_SECONDS = 40  # but some operators take longer
CHECK_SECONDS = 5


class LayoutError(pytest.UsageError):
    """Something in dish.yaml is not right. The message never shows a value."""

    def __init__(self, path, message):
        super().__init__(f"{FILE}: {path}: {message}" if path else f"{FILE}: {message}")


class DishRefused(Exception):
    """The dish does not do this; the message says why."""


# The description


def number(path, value, least=-math.inf, most=math.inf):
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise LayoutError(path, "must be a number")
    if not least <= value <= most:
        raise LayoutError(path, f"must be {least:g} to {most:g}")
    return value


def mapping(path, value, known=None):
    if not isinstance(value, dict):
        raise LayoutError(path, "must be a list of names with a value")
    for name in value:
        if known is not None and name not in known:
            where = f"{path}.{name}" if path else str(name)
            raise LayoutError(where, f"unknown; known: {', '.join(known)}")
    return value


def degrees(name):
    """Return the position of a satellite: 19.2E is 19.2 and 0.8W is -0.8."""
    return float(name[:-1]) * (-1 if name.endswith("W") else 1)


def tuning(row, lnb):
    """Return (high band, properties for the driver) of a transponder, in the words of `si`."""
    for name in ("frequency", "symbol_rate"):
        if type(row.get(name)) is not int:
            raise ValueError(f"{name}: must be a whole number")
    if row.get("polarisation") not in tuple(si.tables.POLARISATIONS):
        raise ValueError(f"polarisation: must be one of {', '.join(si.tables.POLARISATIONS)}")
    generation, modulation = row.get("generation", 1), row.get("modulation", "auto")
    if generation not in GENERATIONS["dvb-s"]:
        raise ValueError("generation: must be 1 or 2")
    if modulation not in (*MODULATIONS, "auto"):
        raise ValueError(f"modulation: must be one of {', '.join(MODULATIONS)}, auto")
    if row.get("fec", "auto") not in (*FECS, "auto"):
        raise ValueError(f"fec: must be one of {', '.join(FECS)}, auto")
    high = row["frequency"] >= lnb["above"] * 1000
    down = abs(row["frequency"] - round(lnb["high" if high else "low"] * 1000))
    if not LOWEST <= down <= HIGHEST:
        raise ValueError("frequency: this LNB cannot receive it; it must be in kHz")
    if modulation == "auto" and generation == 1:
        modulation = "qpsk"  # there is no other
    properties = [
        (GENERATION, GENERATIONS["dvb-s"][generation]),
        (FREQUENCY, down),
        (MODULATION, MODULATIONS.get(modulation, MODULATION_AUTO)),
        (SYMBOL_RATE, row["symbol_rate"]),
        (FEC, FECS.get(row.get("fec"), FEC_AUTO)),
        (INVERSION, 2),  # these three: the tuner finds out
    ]
    if generation == 2:
        properties += [(ROLLOFF, 3), (PILOT, 2)]
    for name, command in (("stream", STREAM), ("pls", PLS)):
        if row.get(name) is not None:
            properties.append((command, row[name]))
    return high, properties


class Layout:
    """What is on the other end of the cable: the content of dish.yaml."""

    def __init__(self, given):
        mapping("", given, ("lnb", "motor", "satellites"))
        lnb = mapping("lnb", given.get("lnb") or {}, UNIVERSAL)
        self.lnb = {**UNIVERSAL, **{name: number(f"lnb.{name}", lnb[name], 1) for name in lnb}}
        self.motor = self._motor(given["motor"]) if given.get("motor") else None
        listed = mapping("satellites", given.get("satellites") or {})
        if not listed:
            raise LayoutError("satellites", "must name at least one")
        self.satellites = {name: self._satellite(name, listed[name]) for name in listed}
        if self.motor and self.motor["home"] not in self.satellites:
            raise LayoutError("motor.home", "must be one of the satellites")

    @classmethod
    def read(cls, path):
        try:
            given = yaml.load(Path(path).read_text(encoding="utf-8"), Loader)
        except (yaml.YAMLError, UnicodeDecodeError):  # its message can show a value
            raise LayoutError("", "is not YAML") from None
        return cls(given)

    @staticmethod
    def _motor(given):
        known = ("home", "degrees_per_second", "check", "settle", "limit", "latitude", "longitude")
        mapping("motor", given, known)
        for name in known[:3]:
            if name not in given:
                raise LayoutError(f"motor.{name}", "is missing")
        if number("motor.degrees_per_second", given["degrees_per_second"]) <= 0:
            raise LayoutError("motor.degrees_per_second", "must be more than 0")
        check = mapping("motor.check", given["check"])
        for name in ("frequency", "polarisation", "symbol_rate", "network", "transport"):
            if name not in check:
                raise LayoutError(f"motor.check.{name}", "is missing")
        try:
            tuning(check, UNIVERSAL)
        except ValueError as error:
            raise LayoutError("motor.check", str(error)) from None
        motor = {"settle": 5, "limit": 65, **given}
        number("motor.settle", motor["settle"], 0, 600)
        number("motor.limit", motor["limit"], 1, diseqc.FARTHEST)
        for name, most in (("latitude", 90), ("longitude", 180)):
            if name in motor:
                number(f"motor.{name}", motor[name], -most, most)
        return motor

    def _satellite(self, name, given):
        path = f"satellites.{name}"
        if not reception.satellite(name):
            raise LayoutError(path, "must be a position such as 19.2E")
        given = mapping(path, given or {}, ("port", "second_port", *TURNS))
        for port, most in (("port", 4), ("second_port", 16), ("stored", 255)):
            if port in given:
                try:
                    diseqc.number(given[port], most, "it")
                except ValueError:
                    raise LayoutError(f"{path}.{port}", f"must be 1 to {most}") from None
        turns = [each for each in TURNS if each in given]
        if len(turns) > 1:
            raise LayoutError(path, f"only one of {', '.join(TURNS)}")
        if turns and not self.motor:
            raise LayoutError(path, "turns, but there is no motor")
        if self.motor and not turns:
            raise LayoutError(path, f"does not say how to turn there: {', '.join(TURNS)}")
        given = dict(given)
        if "calculated" in given:
            if given.pop("calculated") is not True:
                raise LayoutError(f"{path}.calculated", "must be true")
            if "latitude" not in self.motor or "longitude" not in self.motor:
                raise LayoutError(path, "calculated needs motor.latitude and motor.longitude")
            place = self.motor["latitude"], self.motor["longitude"]
            try:
                given["angle"] = diseqc.motor_angle(*place, degrees(name))
            except ValueError as error:
                raise LayoutError(path, str(error)) from None
            limit = self.motor["limit"]
            if abs(given["angle"]) > limit:  # without the angle: it gives the place away
                raise LayoutError(path, f"is further than motor.limit, {limit:g} degrees")
        elif "angle" in given:
            angle, limit = number(f"{path}.angle", given["angle"]), self.motor["limit"]
            if abs(angle) > limit:
                raise LayoutError(path, f"turns more than motor.limit, {limit:g} degrees")
        return given

    def turn(self, satellite):
        """Return the command that turns the motor to a satellite."""
        about = self.satellites[satellite]
        if "stored" in about:
            return diseqc.go_to_stored(about["stored"])
        return diseqc.go_to_angle(about["angle"])

    def seconds(self, start, end):
        """Return how long to wait for the motor. `start` None: nobody knows where it is.

        A motor turns up to 1.18 times as far as the satellites are apart in the sky.
        """

        def apart(one, two):
            sky = abs(degrees(one) - degrees(two)) * 1.2
            angles = [self.satellites[each].get("angle") for each in (one, two)]
            return sky if None in angles else max(sky, abs(angles[0] - angles[1]))

        far = max(apart(each, end) for each in ([start] if start else self.satellites))
        return far / self.motor["degrees_per_second"] + self.motor["settle"]


# What controls it


class DishControl(ABC):
    """The connection point for whatever has the tuner and sends the commands.

    Raise NoResult(Reason.CONNECTION, ...) when it cannot be reached. A test does not use it
    directly, but through `Dish`.
    """

    def open(self):  # noqa: B027 - not every control has something to do here
        """Get ready."""

    @abstractmethod
    def carry_out(self, steps):
        """Do these steps in order, and switch the power on the cable off at the end.

            {"do": "voltage", "volt": 13 or 18}
            {"do": "tone", "on": true or false}
            {"do": "diseqc", "command": "e01038f0"}
            {"do": "wait", "seconds": 1.5}
            {"do": "tune", "properties": [[command, value], ...], "limit": seconds}
            {"do": "read", "pids": [0, 16, 17], "least": 11, "seconds": 40}

        The properties are those of linux/dvb/frontend.h, without DTV_CLEAR and DTV_TUNE.
        Return an answer for every `tune` and `read`, in order: {"lock": seconds or None,
        "error": text or None}, and {"sections": [[pid, "hex"], ...]}. Without a lock nothing
        is read. After `least` seconds reading may stop when every pid gave something and all
        tables are complete, and it stops after `seconds`.
        """

    def close(self):  # noqa: B027
        """Stop. Also called when `open` failed."""


class ReceiverDish(DishControl):
    """A tuner of a receiver, that enigma2 does not use at that moment. Needs python3 there.

    Nothing is written on the receiver, and enigma2 does not notice it.
    """

    IN_USE = 16

    def __init__(self, dut, frontend=0, demux=0):
        self._dut, self._numbers = dut, (frontend, demux)

    def carry_out(self, steps):
        source = Path(__file__).with_name("dish_inside.py").read_text(encoding="utf-8")
        limit = 30 + sum(each.get("seconds", 0) + each.get("limit", 0) for each in steps)
        words = ["python3", "-c", source, *map(str, self._numbers), json.dumps(steps)]
        done = self._dut.run(words, timeout=limit)
        if done.code == self.IN_USE:
            raise NoResult(Reason.BUSY, f"tuner {self._numbers[0]} is in use")
        if done.code:
            why = done.stderr.strip().rpartition("\n")[2]
            raise NoResult(Reason.ERROR, f"the tuner does not work: {why}")
        return json.loads(done.stdout)


class PretendMotor:
    """A motor with its own idea of time: it turns while there is power on the cable.

    stored   {number: angle}, what is stored in it
    at       the angle at the start
    """

    def __init__(self, stored=None, at=0.0, degrees_per_second=1.5):
        self.stored, self.speed = dict(stored or {}), degrees_per_second
        self.angle = self.target = at

    def hear(self, command):
        if command[:3] == b"\xe0\x31\x6b":
            self.target = self.stored.get(command[3], self.target)
        elif command[:3] == b"\xe0\x31\x6e":
            sixteenths = (command[3] & 0x0F) << 8 | command[4]
            self.target = sixteenths / 16 * (1 if command[3] >> 4 == 0xE else -1)

    def pass_time(self, seconds):
        way = self.target - self.angle
        self.angle += math.copysign(min(abs(way), seconds * self.speed), way)

    def lose_power(self):
        self.target = self.angle


class PretendDish(DishControl):
    """A dish without any hardware, for tests of your own scans and of dish.yaml.

    on_air    {position: [(transponder, transport stream), ...]}
    ports     {position: (port, second_port)}: how the switches are really connected; None is
              no switch
    motor     a PretendMotor, and with it
    seen_at   {position: angle at which the motor sees this satellite}

    It keeps what it was sent in `commands`. Waiting takes no time.
    """

    BEAM = 0.7  # degrees; further away there is no signal

    def __init__(self, on_air, ports=None, motor=None, seen_at=None):
        self.on_air, self.ports, self.motor = on_air, ports or {}, motor
        self.seen_at = seen_at or {}
        self.commands = []

    def carry_out(self, steps):
        self._volt, self._tone, self._chosen, self._received = 0, False, [None, None], None
        answers = []
        for step in steps:
            answer = getattr(self, f"do_{step['do']}")(step)
            if answer is not None:
                answers.append(answer)
        if self.motor:
            self.motor.lose_power()
        return answers

    def do_voltage(self, step):
        self._volt = step["volt"]

    def do_tone(self, step):
        self._tone = step["on"]

    def do_wait(self, step):
        if self.motor and self._volt:
            self.motor.pass_time(step["seconds"])

    def do_diseqc(self, step):
        command = bytes.fromhex(step["command"])
        self.commands.append(step["command"])
        if command[:3] == b"\xe0\x10\x38":
            self._chosen[0] = (command[3] >> 2 & 3) + 1
        elif command[:3] == b"\xe0\x10\x39":
            self._chosen[1] = (command[3] & 0x0F) + 1
        elif self.motor and self._volt:
            self.motor.hear(command)

    def _sees(self, position):
        if self.motor and abs(self.motor.angle - self.seen_at[position]) > self.BEAM:
            return False
        wanted = self.ports.get(position, (None, None))
        return all(
            port in (None, chosen) for port, chosen in zip(wanted, self._chosen, strict=True)
        )

    def do_tune(self, step):
        asked = dict(step["properties"])
        frequency = asked[FREQUENCY] + UNIVERSAL["high" if self._tone else "low"] * 1000
        self._received = None
        for position, transponders in self.on_air.items():
            if not self._volt or not self._sees(position):
                continue
            for row, data in transponders:
                if (
                    abs(row["frequency"] - frequency) <= 2000
                    and (row["polarisation"] in "hl") == (self._volt == 18)
                    and abs(row["symbol_rate"] - asked[SYMBOL_RATE]) <= 50_000
                    and GENERATIONS["dvb-s"][row.get("generation", 1)] == asked[GENERATION]
                    and row.get("stream") == asked.get(STREAM)
                ):
                    self._received = data
                    return {"lock": 0.1, "error": None}
        return {"lock": None, "error": None}

    def do_read(self, step):
        found = si.sections_in(self._received, step["pids"]) if self._received else ()
        return {"sections": [[pid, bytes(section).hex()] for pid, section in found]}


# What a test uses


@dataclass(frozen=True)
class Reception:
    """What came of one transponder."""

    satellite: str
    transponder: dict
    lock: float | None  # seconds until there was a signal; None: there was none
    found: si.Found | None  # what its tables say
    error: str | None = None  # the driver refused these values


class Dish:
    """The dish of `layout`.

    allowed      raises an error if this test may not turn it
    lock_limit   seconds to wait for a signal
    """

    def __init__(self, control, layout, allowed=lambda: None, lock_limit=4):
        self._control, self.layout, self._allowed = control, layout, allowed
        self._lock_limit = lock_limit
        self.at = None  # which satellite it points at, as far as anybody knows
        self.moved = False  # whether it still has to go home

    def scan(self, satellite, transponders, seconds=READ_SECONDS, pids=()):
        """Read the tables of transponders of a satellite; return a Reception for each.

        transponders   as `si.read_list` and `Found.satellite` give them. Needed are
                       frequency (kHz), polarisation and symbol_rate
        seconds        the longest time to read each of them; it ends earlier when all tables
                       are complete, but not in the first 11 seconds
        pids           where an operator sends a list of its own, next to the usual places
        """
        if satellite not in self.layout.satellites:
            raise DishRefused(f"{satellite} is not in the description of the dish ({FILE})")
        rows = [(row, *tuning(row, self.layout.lnb)) for row in transponders]  # all, at first
        if self.layout.motor and self.at != satellite:
            self._allowed()
            self._turn(satellite)
        return [self._receive(satellite, *row, seconds, pids) for row in rows]

    def go_home(self):
        """Turn back to `motor.home`, and make sure that it is there."""
        if not self.moved:
            return
        home, check = self.layout.motor["home"], self.layout.motor["check"]
        try:
            self._turn(home)
            row = (check, *tuning(check, self.layout.lnb))
            there = self._receive(home, *row, CHECK_SECONDS, ())
        except (Exception, NoResult) as error:
            raise self._not_home(str(error) or type(error).__name__) from error
        wanted = check["network"], check["transport"]
        if there.lock is None:
            raise self._not_home("there is no signal of motor.check")
        if there.found.own_ids != wanted:
            got = ":".join(map(str, there.found.own_ids or ())) or "no numbers"
            raise self._not_home(f"received {got} instead of {wanted[0]}:{wanted[1]}")
        self.moved = False
        evidence.step(f"the dish is at {home} again; its signal is there")

    def _not_home(self, why):
        self.at = None
        return NoResult(
            Reason.NOT_RESTORED, f"the dish may not be at {self.layout.motor['home']}: {why}"
        )

    def _turn(self, satellite):
        start, self.at, self.moved = self.at, None, True
        evidence.step(f"turn the dish to {satellite}")
        self._control.carry_out(
            [
                {"do": "tone", "on": False},
                {"do": "voltage", "volt": 18},  # a motor is faster with that
                {"do": "wait", "seconds": 0.5},
                *self._switches(satellite, True, False),
                {"do": "diseqc", "command": self.layout.turn(satellite).hex()},
                {"do": "wait", "seconds": self.layout.seconds(start, satellite)},
            ]
        )
        self.at = satellite

    def _switches(self, satellite, high_voltage, high_band):
        """Twice: the second switch may only hear what comes after the first one was set."""
        about, steps = self.layout.satellites[satellite], []
        if "second_port" in about:
            steps.append(diseqc.second_switch(about["second_port"]))
        if "port" in about:
            steps.append(diseqc.switch(about["port"], high_voltage, high_band))
        return [
            step
            for command in steps * 2
            for step in (
                {"do": "diseqc", "command": command.hex()},
                {"do": "wait", "seconds": 0.1},
            )
        ]

    def _receive(self, satellite, row, high_band, properties, seconds, pids):
        high_voltage = row["polarisation"] in "hl"
        tuned, read = self._control.carry_out(
            [
                {"do": "tone", "on": False},
                {"do": "voltage", "volt": 18 if high_voltage else 13},
                {"do": "wait", "seconds": 0.2},
                *self._switches(satellite, high_voltage, high_band),
                {"do": "tone", "on": high_band},
                {"do": "wait", "seconds": 0.05},
                {"do": "tune", "properties": properties, "limit": self._lock_limit},
                {
                    "do": "read",
                    "pids": [*si.tables.PIDS, *pids],
                    "least": min(LEAST_SECONDS, seconds),
                    "seconds": seconds,
                },
            ]
        )
        found = None
        if tuned["lock"] is not None:
            found = si.from_sections((pid, bytes.fromhex(each)) for pid, each in read["sections"])
        return Reception(satellite, row, tuned["lock"], found, tuned["error"])


@pytest.fixture
def dish_control():
    """Return the DishControl to use. Make a fixture with this name in your conftest.py."""
    pytest.skip("no dish is connected; see `dish_control` in docs/si.md")


@pytest.fixture
def dish_layout(request):
    """Return the Layout: dish.yaml in the root directory of pytest."""
    path = request.config.rootpath / FILE
    if not path.is_file():
        pytest.skip(f"there is no {FILE}; see docs/si.md")
    return Layout.read(path)


@pytest.fixture
def dish(request, dut, dish_layout, dish_control):
    """The dish. It is at home again after the test, also when the test failed."""
    result = Dish(dish_control, dish_layout, allowed=allowed.check(request, dut, ACTION))
    try:
        dish_control.open()
        yield result
    finally:
        try:
            result.go_home()
        finally:
            dish_control.close()
