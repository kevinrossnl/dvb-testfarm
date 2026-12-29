# SPDX-License-Identifier: GPL-2.0-or-later
"""Is there mains, or does the UPS run on its battery? docs/power-cut.md explains it.

    python -m dvb_testfarm.supply supply.yaml

Three states, and `unknown` is not the same as a power cut: then no disruptive test begins,
but nothing is stopped either. Nothing here switches anything off.
"""

import argparse
import json
import math
import os
import shlex
import socket
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import pytest
import yaml

from .config import ConfigError, Loader, address, fields, text
from .outcome import NoResult, Reason

MAINS, BATTERY, UNKNOWN = "mains", "battery", "unknown"
PORT = 3493  # of NUT
ANSWER = 3  # seconds that a UPS gets to answer
LONGEST = 1_000_000  # bytes of an answer
OLD = 60  # seconds after which a file with the state says nothing any more
POLL = 2
NOT_YET = 75  # exit code: try again later


@dataclass(frozen=True)
class State:
    """What the UPS says. `charge` is in percent and `left` in seconds; None: it does not say."""

    kind: str
    charge: float | None = None
    left: float | None = None
    since: float | None = None  # when the battery began, in seconds since 1970
    why: str = ""  # with `unknown`

    def __str__(self):
        cells = [self.kind]
        if self.charge is not None:
            cells.append(f"battery {self.charge:g}%")
        if self.left is not None:
            cells.append(f"about {self.left / 60:.0f} minutes left")
        return ", ".join(cells) + (f": {self.why}" if self.why else "")


def unknown(why):
    return State(UNKNOWN, why=why)


# Where it comes from


class Nut:
    """A UPS behind NUT (Network UPS Tools), or something that speaks its protocol."""

    def __init__(self, address, name="ups", port=PORT):
        self.address, self.name, self.port = address, name, port

    def read(self):
        try:
            return self.state(self._ask())
        except OSError as error:  # its text can hold the address
            return unknown(f"the UPS does not answer ({type(error).__name__})")
        except ValueError as error:
            return unknown(str(error))

    def _ask(self):
        """Return what the UPS knows, as {name: value}."""
        end = f"END LIST VAR {self.name}"
        with socket.create_connection((self.address, self.port), timeout=ANSWER) as connection:
            connection.sendall(f"LIST VAR {self.name}\n".encode())
            limit = time.monotonic() + ANSWER
            data = b""
            while True:
                more = connection.recv(4096)
                data += more
                lines = data.decode(errors="replace").split("\n")
                if lines[0].startswith("ERR"):
                    raise ValueError(f"the UPS says {lines[0].strip()}")
                if end in (line.strip() for line in lines[:-1]):
                    break
                if not more or len(data) > LONGEST or time.monotonic() > limit:
                    raise ValueError("the UPS gives only a part of its answer")
        found = {}
        for line in lines:
            words = shlex.split(line) if line.startswith("VAR ") else []
            if len(words) == 4:
                found[words[2]] = words[3]
        return found

    @staticmethod
    def state(found):
        words = found.get("ups.status", "").split()
        charge, left = number(found.get("battery.charge")), number(found.get("battery.runtime"))
        if "OB" in words or "FSD" in words:
            # LB: the battery is nearly empty, whatever the numbers say.
            return State(BATTERY, charge, 0 if {"LB", "FSD"} & set(words) else left)
        if "OL" in words:
            return State(MAINS, charge, left)
        return unknown(f"the status is {' '.join(words) or 'missing'}")


class File:
    """A file that another program keeps up to date with `write`."""

    def __init__(self, path):
        self.path = Path(path).expanduser()

    def read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            seen = data.pop("seen")
            state = State(**data)
            age = time.time() - seen
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return unknown("the file with the state cannot be read")
        if not -OLD <= age <= OLD:
            return unknown("the file with the state is old")
        return state


def write(path, state):
    """Keep `state` for `File`. A reader never sees half of it."""
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(path.name + ".new")
    new.write_text(json.dumps({**asdict(state), "seen": time.time()}), encoding="utf-8")
    os.replace(new, path)


def number(value):
    try:
        found = float(value)
    except (TypeError, ValueError):
        return None
    return found if math.isfinite(found) and found >= 0 else None


# supply.yaml


@dataclass(frozen=True)
class Supply:
    """What supply.yaml says, and what follows from it. The times are in seconds."""

    source: object
    lasts: float  # how long a full battery lasts with everything on
    stop_after: float = 60
    needs: float = 0  # kept for what comes after the tests, such as shutting down
    charge: float = 50  # percent that a disruptive test needs

    def read(self):
        return self.source.read()

    def left(self, state, now=None):
        """Return how long the battery still lasts: the least of what we know."""
        now = time.time() if now is None else now
        passed = 0 if state.since is None else max(0, now - state.since)
        known = [self.lasts - passed]
        if state.charge is not None:
            known.append(self.lasts * state.charge / 100)
        if state.left is not None:
            known.append(state.left)
        return max(0, min(known))

    def must_stop(self, state, now=None):
        """Say whether the tests have to stop. A short dip is no reason."""
        now = time.time() if now is None else now
        if state.kind != BATTERY:
            return False
        long = state.since is not None and now - state.since >= self.stop_after
        return long or self.left(state, now) <= self.needs


class Watch:
    """A Supply that remembers since when the battery is in use."""

    def __init__(self, supply):
        self.supply, self._since = supply, None

    def look(self):
        state = self.supply.read()
        if state.kind != BATTERY:
            self._since = None
            return state
        if state.since is not None:
            self._since = state.since
        elif self._since is None:
            self._since = time.time()
        return State(**{**asdict(state), "since": self._since})

    def stop(self, state):
        return self.supply.must_stop(state)

    def wait(self, disruptive=False):
        """Return when a test may begin; raise NoResult when it may not."""
        while (state := self.look()).kind == BATTERY:
            if self.stop(state):
                raise no_power("there is a power cut")
            time.sleep(POLL)
        if not disruptive:
            return
        if state.kind == UNKNOWN:
            raise no_power(f"a disruptive test needs to know that there is mains; {state.why}")
        if state.charge is None or state.charge < self.supply.charge:
            has = "unknown" if state.charge is None else f"{state.charge:g}%"
            needs = f"{self.supply.charge:g}%"
            raise no_power(f"a disruptive test needs a battery of {needs}, and it is {has}")


def no_power(why):
    return NoResult(Reason.POWER, why, repeat=False)


def above(least, most, inclusive=False):
    def check(value, path):
        good = isinstance(value, (int, float)) and not isinstance(value, bool)
        if not good or not (least < value or (inclusive and value == least)) or value > most:
            first = "from" if inclusive else "above"
            raise ConfigError(path, f"must be a number {first} {least} up to {most}")
        return value

    return check


def nut(value, path):
    known = {"address": address, "name": text, "port": above(0, 65535)}
    return Nut(**fields(value, path, known, required=("address",)))


FIELDS = {
    "nut": nut,
    "file": lambda value, path: File(text(value, path)),
    "lasts_minutes": above(0, 1440),
    "stop_after_seconds": above(0, 86400, inclusive=True),
    "keep_minutes": above(0, 1440, inclusive=True),
    "charge": above(0, 100, inclusive=True),
}


def parse(data):
    found = fields(data, "", FIELDS, required=("lasts_minutes",))
    sources = [found.pop(name) for name in ("nut", "file") if name in found]
    if len(sources) != 1:
        raise ConfigError("", "needs `nut` or `file`, and not both")
    given = {
        "lasts": found["lasts_minutes"] * 60,
        "stop_after": found.get("stop_after_seconds", Supply.stop_after),
        "needs": found.get("keep_minutes", 0) * 60,
        "charge": found.get("charge", Supply.charge),
    }
    if given["stop_after"] + given["needs"] > given["lasts"]:
        raise ConfigError(
            "lasts_minutes", "is less than `stop_after_seconds` and `keep_minutes` together"
        )
    return Supply(sources[0], **given)


def load(path):
    path = Path(path)
    try:
        return parse(yaml.load(path.read_text(encoding="utf-8"), Loader))  # a SafeLoader
    except ConfigError as error:  # it names the other file
        why = str(error).removeprefix("devices.yaml: ")
    except OSError as error:
        why = f"cannot be read: {error.strerror}"
    except (yaml.YAMLError, ValueError):
        why = "this is not valid YAML"
    raise pytest.UsageError(f"{path.name}: {why}")


def main(arguments=None):
    parser = argparse.ArgumentParser(
        prog="python -m dvb_testfarm.supply",
        description="Is there mains? Exit code 0: yes. 75: no, or that is not known.",
    )
    parser.add_argument("file", metavar="FILE", help="such as supply.yaml")
    try:
        state = load(parser.parse_args(arguments).file).read()
    except pytest.UsageError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(state)
    return 0 if state.kind == MAINS else NOT_YET


if __name__ == "__main__":
    sys.exit(main())
