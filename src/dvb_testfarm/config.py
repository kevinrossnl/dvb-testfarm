# SPDX-License-Identifier: GPL-2.0-or-later
"""Read devices.yaml.

A message about a mistake names the field, never the value: somebody may have
typed a password in the wrong place.
"""

import math
import re
import zoneinfo
from dataclasses import dataclass, field
from datetime import time, timedelta
from pathlib import Path

import pytest
import yaml

from .needs import ACTION, PROPERTY, Impact
from .reception import problem
from .secrets import NAME as SECRET_NAME
from .secrets import Secret

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ROLES = ("free", "in-use")
ON_UNHEALTHY = ("set-aside", "recover", "warn")
FILLED_IN = ("kind", "model", "receiver", "system")  # properties every place has by itself

DEVICE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
TIME = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")
SECRET_FIELD = re.compile(
    r"(^|[._-])(api_?key|auth|credentials?|key|pass(code|phrase|wd|word)?|pin|pwd?|secret|token)s?$",
    re.IGNORECASE,
)
LOGIN_IN_ADDRESS = re.compile(r"://[^/\s]*@")


class ConfigError(pytest.UsageError):
    """Something in devices.yaml is not right."""

    def __init__(self, path, message):
        super().__init__(f"devices.yaml: {path}: {message}" if path else f"devices.yaml: {message}")


@dataclass(frozen=True)
class Window:
    """A part of the day in which a device may be used."""

    start: time
    end: time
    days: tuple  # numbers, Monday is 0; the day on which the window starts
    zone: zoneinfo.ZoneInfo

    def is_open(self, now):
        local = now.astimezone(self.zone)
        moment, today = local.time(), local.weekday()
        if self.start < self.end:
            return self.start <= moment < self.end and today in self.days
        yesterday = (local.date() - timedelta(days=1)).weekday()
        return (moment >= self.start and today in self.days) or (
            moment < self.end and yesterday in self.days
        )

    @property
    def text(self):
        days = "" if len(self.days) == 7 else " on " + ", ".join(DAYS[day] for day in self.days)
        return f"{self.start:%H:%M}-{self.end:%H:%M} {self.zone.key}{days}"


@dataclass(frozen=True)
class Device:
    """What devices.yaml says about one device."""

    name: str
    kind: str
    model: str | None = None
    address: str | None = None
    properties: dict = field(default_factory=dict)
    labels: tuple = ()
    role: str | None = None  # None: free, but a receiver counts as in use
    windows: tuple = ()  # none: always
    forbidden: tuple = ()
    impact: Impact = Impact.SAFE
    max_wait: float = 600
    on_unhealthy: str = "set-aside"
    settings: dict = field(default_factory=dict)
    system: str | None = None  # None: what this kind of place runs by itself

    def is_open(self, now):
        return not self.windows or any(window.is_open(now) for window in self.windows)


@dataclass(frozen=True)
class Config:
    devices: tuple = ()
    enable: tuple = ()


class Loader(yaml.SafeLoader):
    """YAML without two of its traps: a key given twice, and 22:00 read as 1320."""

    def construct_mapping(self, node, deep=False):
        keys = set()
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode) and key.tag != "tag:yaml.org,2002:merge":
                if key.value in keys:
                    raise yaml.constructor.ConstructorError(
                        None, None, "the key is there twice", key.start_mark
                    )
                keys.add(key.value)
        return super().construct_mapping(node, deep)

    def construct_number(self, node):
        if ":" in node.value:
            return node.value
        if node.tag.endswith(":int"):
            return self.construct_yaml_int(node)
        return self.construct_yaml_float(node)


for _kind in ("int", "float"):
    Loader.add_constructor(f"tag:yaml.org,2002:{_kind}", Loader.construct_number)


def load_config(path):
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        reason = getattr(error, "strerror", None) or "not UTF-8 text"
        raise ConfigError("", f"cannot read {path}: {reason}") from None
    try:
        data = yaml.load(text, Loader)  # a SafeLoader
    except yaml.YAMLError as error:
        # The message of the reader quotes the file, so only its place is used.
        mark = getattr(error, "problem_mark", None)
        twice = getattr(error, "problem", "") == "the key is there twice"
        problem = error.problem if twice else "this is not valid YAML"
        raise ConfigError(f"line {mark.line + 1}" if mark else "", problem) from None
    except ValueError:  # a date or number that does not exist
        raise ConfigError("", "a value is not valid YAML; put it in quotes") from None
    return parse_config(data)


def parse_config(data):
    known = {"enable": texts, "devices": devices}
    if not isinstance(data, dict):
        raise ConfigError("", "must be a mapping with `devices`")
    return Config(**fields(data, "", known, required=("devices",)))


def join(path, name):
    return f"{path}.{name}" if path else str(name)


def fields(data, path, known, required=()):
    """Check a mapping field by field. `known` has a check for every field."""
    if not isinstance(data, dict):
        raise ConfigError(path, "must be a mapping")
    for name in data:
        if name not in known:
            raise ConfigError(join(path, name), f"unknown field; known: {', '.join(known)}")
    for name in required:
        if name not in data:
            raise ConfigError(join(path, name), "is missing")
    return {name: known[name](value, join(path, name)) for name, value in data.items()}


def text(value, path):
    if not isinstance(value, str) or not value:
        raise ConfigError(path, "must be text; put it in quotes if it looks like something else")
    return value


def items(value, path, check):
    if not isinstance(value, list):
        raise ConfigError(path, "must be a list")
    return tuple(check(part, f"{path}[{index}]") for index, part in enumerate(value))


def texts(value, path):
    return items(value, path, text)


def one_of(*choices):
    def check(value, path):
        if value not in choices or not isinstance(value, str):
            raise ConfigError(path, f"must be one of {', '.join(choices)}")
        return value

    return check


def devices(value, path):
    if not isinstance(value, dict) or not value:
        raise ConfigError(path, "must be a mapping with at least one device")
    for name in value:
        if not isinstance(name, str) or not DEVICE_NAME.fullmatch(name):
            raise ConfigError(path, "the name of a device has letters, digits, - and _ only")
    return tuple(
        Device(name=name, **fields(part, join(path, name), DEVICE_FIELDS, required=("kind",)))
        for name, part in value.items()
    )


def address(value, path):
    if "@" in text(value, path):
        raise ConfigError(path, "holds a login; give the address only")
    return value


def seconds(value, path):
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    if not number or not math.isfinite(value) or value < 0:
        raise ConfigError(path, "must be a number of seconds, 0 or more")
    return value


def impact(value, path):
    return Impact.from_text(one_of(*Impact.names())(value, path))


def action(value, path):
    if not ACTION.fullmatch(text(value, path)):
        raise ConfigError(path, "the name of an action is one word in lower case")
    return value


def simple(value, path):
    """Check a value that is a text, a number, true or false, or a list of those."""
    for part in value if isinstance(value, list) else [value]:
        if not isinstance(part, (str, int, float)):
            raise ConfigError(path, "must be text, a number, true or false, or a list of those")
        if isinstance(part, str) and LOGIN_IN_ADDRESS.search(part):
            raise ConfigError(path, "holds a login; give the address only")
    return value


def no_literal_secret(name, value, path):
    if SECRET_FIELD.search(name) and not isinstance(value, bool):
        raise ConfigError(
            path, "looks like a secret; write {secret: NAME} and keep the value out of this file"
        )


def properties(value, path):
    if not isinstance(value, dict):
        raise ConfigError(path, "must be a mapping")
    for name, part in value.items():
        if not isinstance(name, str) or not PROPERTY.fullmatch(name):
            raise ConfigError(path, "the name of a property is like tuners or signal.satellite")
        if name in FILLED_IN:
            raise ConfigError(join(path, name), "is filled in by dvb-testfarm")
        no_literal_secret(name, part, join(path, name))
        simple(part, join(path, name))
        if wrong := problem(name, part):
            raise ConfigError(join(path, name), wrong)
    return value


def settings(value, path):
    if not isinstance(value, dict):
        raise ConfigError(path, "must be a mapping")
    return {name: setting(name, part, join(path, name)) for name, part in value.items()}


def setting(name, value, path):
    if isinstance(value, dict) and set(value) == {"secret"}:
        secret = value["secret"]
        if not isinstance(secret, str) or not SECRET_NAME.fullmatch(secret):
            raise ConfigError(
                path, "the name of a secret has capitals, digits and _ only, like TV_PASSWORD"
            )
        return Secret(secret)
    no_literal_secret(str(name), value, path)
    return simple(value, path)


def moment(value, path):
    match = TIME.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ConfigError(path, "must be a time like 22:00")
    return time(int(match[1]), int(match[2]))


def zone(value, path):
    try:
        return zoneinfo.ZoneInfo(text(value, path))
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        raise ConfigError(
            path,
            "this time zone is not known on this computer; use a name like Europe/Amsterdam"
            " (Windows also needs `pip install tzdata`)",
        ) from None


def window(value, path):
    known = {
        "from": moment,
        "to": moment,
        "timezone": zone,
        "days": lambda days, path: items(days, path, one_of(*DAYS)),
    }
    found = fields(value, path, known, required=("from", "to", "timezone"))
    if found["from"] == found["to"]:
        raise ConfigError(path, "starts and ends at the same time; leave it out for the whole day")
    days = tuple(sorted({DAYS.index(day) for day in found.get("days", DAYS)}))
    if not days:
        raise ConfigError(f"{path}.days", "must name at least one day")
    return Window(found["from"], found["to"], days, found["timezone"])


def windows(value, path):
    if value == []:
        raise ConfigError(path, "must have at least one window; leave it out for always")
    return items(value, path, window)


DEVICE_FIELDS = {
    "kind": text,
    "system": text,
    "model": text,
    "address": address,
    "properties": properties,
    "labels": texts,
    "role": one_of(*ROLES),
    "windows": windows,
    "forbidden": lambda value, path: items(value, path, action),
    "impact": impact,
    "max_wait": seconds,
    "on_unhealthy": one_of(*ON_UNHEALTHY),
    "settings": settings,
}
