# SPDX-License-Identifier: GPL-2.0-or-later
"""Read rounds.yaml: which devices are in a round, and when it may start by itself.

A schedule does nothing until it says `enabled: true`. The times are those of the clock on
the wall, in a time zone that is named. The timer of GitHub and Forgejo only knows UTC, so it
looks more often than needed, and `due` decides.
"""

import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml

from .config import DAYS, ConfigError, Loader, fields, items, moment, one_of, seconds, text, zone
from .queue import PRIORITIES, needs

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
FILLED_IN = ("--dut", "--dut-supply", "--dut-config", "--dut-report", "--junitxml", "--junit-xml")
CONSENT = "--dut-allow-in-use"
WAIT = 1800  # seconds


class PlanError(pytest.UsageError):
    """Something in rounds.yaml is not right."""


@dataclass(frozen=True)
class Schedule:
    at: time
    timezone: ZoneInfo
    runner: str  # the label of the runner that starts it
    days: tuple = tuple(range(7))  # Monday is 0
    enabled: bool = False

    def last(self, now):
        """Return the last moment before `now` at which the round had to start."""
        today = now.astimezone(self.timezone).date()
        for back in range(9):  # a week, and a day more on both sides
            day = today - timedelta(days=back)
            planned = datetime.combine(day, self.at, self.timezone).astimezone(UTC)
            if day.weekday() in self.days and planned <= now:
                return planned
        return None  # no days

    def crons(self, now):
        """Return the lines for a timer in UTC that cover summer and winter."""
        today = now.astimezone(self.timezone).date()
        found = {}
        for ahead in range(366):
            day = today + timedelta(days=ahead)
            planned = datetime.combine(day, self.at, self.timezone).astimezone(UTC)
            found.setdefault(planned.minute, set()).add(planned.hour)
        return [
            f"{minute} {','.join(map(str, sorted(hours)))} * * *"
            for minute, hours in sorted(found.items())
        ]

    @property
    def text(self):
        days = "" if len(self.days) == 7 else " on " + ", ".join(DAYS[day] for day in self.days)
        return f"{self.at:%H:%M} {self.timezone.key}{days}"


@dataclass(frozen=True)
class Planned:
    """A round as rounds.yaml describes it."""

    name: str
    devices: tuple
    options: tuple = ()  # of pytest
    priority: str = "low"
    wait: float = WAIT
    schedule: Schedule | None = None


@dataclass(frozen=True)
class Plan:
    queue: Path
    sources: dict
    rounds: tuple = ()
    supply: Path | None = None  # the file that describes the UPS

    def needs(self, device):
        """Return what a device needs from the queue. It is a source itself."""
        return [device, *self.sources.get(device, ())]


def default_queue():
    """Return a folder that a runner has to keep anyway: the backups are there too."""
    state = Path(os.environ.get("XDG_STATE_HOME") or "~/.local/state").expanduser()
    return state / "dvb-testfarm/queue"


# The fields


def names(value, path):
    found = items(value, path, text)
    if not found:
        raise ConfigError(path, "must name at least one device")
    if len(set(found)) != len(found):
        raise ConfigError(path, "has a device twice")
    return found


def check_options(options, path="the options"):
    """Refuse options of pytest that the round gives itself."""
    for option in options:
        name = option.partition("=")[0]
        if name in FILLED_IN:
            raise ConfigError(path, f"{name} is filled in by the round")
        if option.startswith("@"):
            raise ConfigError(path, "options in another file cannot be checked")
    return tuple(options)


def options(value, path):
    found = check_options(items(value, path, text), path)
    if any(option.partition("=")[0] == CONSENT for option in found):
        raise ConfigError(path, f"{CONSENT}: this consent is for one round, by who starts it")
    return found


def days(value, path):
    found = items(value, path, one_of(*DAYS))
    if not found:
        raise ConfigError(path, "must name at least one day")
    return tuple(sorted({DAYS.index(day) for day in found}))


def yes_or_no(value, path):
    if not isinstance(value, bool):
        raise ConfigError(path, "must be true or false")
    return value


def schedule(value, path):
    return Schedule(**fields(value, path, SCHEDULE, required=("at", "timezone", "runner")))


def rounds(value, path):
    if not isinstance(value, dict):
        raise ConfigError(path, "must be a mapping")
    for name in value:
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ConfigError(path, "the name of a round has letters, digits, - and _ only")
    found = tuple(
        Planned(name=name, **fields(part, f"{path}.{name}", ROUND, required=("devices",)))
        for name, part in value.items()
    )
    runners = {}
    for one in found:
        for device in one.devices if one.schedule else ():
            runner = runners.setdefault(device, one.schedule.runner)
            if runner != one.schedule.runner:
                raise ConfigError(
                    f"{path}.{one.name}.schedule.runner",
                    f"{device} is already used by {runner}, which has its backups",
                )
    return found


def sources(value, path):
    if not isinstance(value, dict):
        raise ConfigError(path, "must be a mapping")
    found = {}
    for device, part in value.items():
        found[device] = items(part, f"{path}.{device}", text)
        try:
            needs([str(device), *found[device]])
        except ValueError as error:
            raise ConfigError(f"{path}.{device}", str(error)) from None
    return found


SCHEDULE = {
    "at": moment,
    "days": days,
    "timezone": zone,
    "runner": text,
    "enabled": yes_or_no,
}
ROUND = {
    "devices": names,
    "options": options,
    "priority": one_of(*PRIORITIES),
    "wait": seconds,
    "schedule": schedule,
}
TOP = {
    "queue": lambda value, path: Path(text(value, path)).expanduser(),
    "sources": sources,
    "supply": lambda value, path: Path(text(value, path)).expanduser(),
    "rounds": rounds,
}


def read_plan(path):
    path = Path(path)

    def wrong(message):
        return PlanError(f"{path.name}: {message}")

    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader)  # a SafeLoader
    except OSError as error:
        raise wrong(f"cannot be read: {error.strerror}") from None
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        twice = getattr(error, "problem", "") == "the key is there twice"
        where = f"line {mark.line + 1}: " if mark else ""
        raise wrong(where + (error.problem if twice else "this is not valid YAML")) from None
    except ValueError:  # not UTF-8, or a date that does not exist
        raise wrong("this is not valid YAML") from None
    try:
        found = fields(data, "", TOP, required=("rounds",))
    except ConfigError as error:  # it names the other file
        raise wrong(str(error).removeprefix("devices.yaml: ")) from None
    if "supply" in found:
        found["supply"] = path.absolute().parent / found["supply"]
    return Plan(**{"queue": default_queue(), "sources": {}, **found})


# What has to start now


def due(plan, runner, now, late):
    """Return [(round, moment)] for the rounds that had to start less than `late` minutes ago."""
    found = []
    for one in plan.rounds:
        if one.schedule and one.schedule.enabled and one.schedule.runner == runner:
            planned = one.schedule.last(now)
            if planned and now - planned <= timedelta(minutes=late):
                found.append((one, planned))
    return found


def claim(plan, planned, moment):
    """Return True for the first who starts a round of this moment, and False for the rest.

    It stays so when the round is cut off: a round that breaks a runner must not start again
    and again.
    """
    folder = plan.queue / "started"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{planned.name}.{moment:%Y%m%dT%H%MZ}"
    try:
        (folder / name).open("x").close()
    except FileExistsError:
        return False
    for old in folder.glob(f"{planned.name}.*"):
        if old.name < name:
            old.unlink(missing_ok=True)
    return True
