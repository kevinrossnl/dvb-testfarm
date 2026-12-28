# SPDX-License-Identifier: GPL-2.0-or-later
"""What a test asks for, and the choice of a place that offers it."""

import re
from dataclasses import dataclass
from enum import IntEnum

import pytest

from .outcome import NoResult, Reason
from .systems.base import DEFAULT

PROPERTY = re.compile(r"[a-z][a-z0-9_-]*(\.[a-z0-9_-]+)*")
ACTION = re.compile(r"[a-z][a-z0-9_-]*")
NEED = re.compile(rf"(?P<name>{PROPERTY.pattern})(\s*(?P<sign>>=|=)\s*(?P<value>\S(.*\S)?))?")


class MarkError(pytest.UsageError):
    """A test asks for something in a way that cannot be read."""


class NoPlace(Exception):
    """No place fits this test; the message says why, for every place."""


class Impact(IntEnum):
    """How much a test can change, from nothing to everything."""

    SAFE = 0  # changes nothing
    REVERSIBLE = 1  # changes something that can be put back
    DISRUPTIVE = 2  # may be hard to undo

    @classmethod
    def names(cls):
        return [impact.text for impact in cls]

    @classmethod
    def from_text(cls, text):
        return cls[text.upper()]

    @property
    def text(self):
        return self.name.lower()


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@dataclass(frozen=True)
class Need:
    """One property: `name`, `name=value` or `name>=number`."""

    text: str
    name: str
    sign: str | None = None
    value: str | float | None = None

    @classmethod
    def parse(cls, text):
        match = NEED.fullmatch(text.strip()) if isinstance(text, str) else None
        try:
            value = float(match["value"]) if match["sign"] == ">=" else match["value"]
        except (TypeError, ValueError):
            raise MarkError(
                f"cannot read the need {text!r}; write `name`, `name=value` or `name>=number`"
            ) from None
        return cls(text.strip(), match["name"], match["sign"], value)

    def fits(self, properties):
        offered = properties.get(self.name)
        if self.sign is None:
            return bool(offered)
        values = offered if isinstance(offered, list) else [offered]
        if self.sign == ">=":
            return any(is_number(value) and value >= self.value for value in values)
        return any(
            value is not None and str(value).lower() == self.value.lower() for value in values
        )


def as_list(value):
    return [value] if isinstance(value, str) else list(value)


@dataclass(frozen=True)
class Needs:
    """Everything the `dut` marks of one test say together."""

    must: tuple = ()
    prefer: tuple = ()
    impact: Impact | None = None  # None: the test does not say
    does: str = ""
    actions: tuple = ()

    @classmethod
    def from_marks(cls, marks):
        """Add up (level, mark) pairs, the level closest to the test first.

        The impact comes from the closest level that has one; the highest when
        that level has more than one.
        """
        must, prefer, actions, impacts = [], [], [], []
        for level, mark in marks:
            more = dict(mark.kwargs)
            must += [Need.parse(text) for text in mark.args]
            prefer += [Need.parse(text) for text in as_list(more.pop("prefer", ()))]
            actions += as_list(more.pop("actions", ()))
            impact, does = more.pop("impact", None), more.pop("does", "")
            if more:
                raise MarkError(
                    f"unknown argument {', '.join(more)}; known: prefer, impact, does, actions"
                )
            if impact is None:
                if does:
                    raise MarkError("`does` without impact; say how disruptive the test is")
                continue
            if impact not in Impact.names():
                raise MarkError(f"impact must be one of {', '.join(Impact.names())}")
            impact = Impact.from_text(impact)
            if impact is Impact.DISRUPTIVE and not does:
                raise MarkError('a disruptive test must say what it does: does="Writes ..."')
            impacts.append((level, -impact, does))
        for name in actions:
            if not isinstance(name, str) or not ACTION.fullmatch(name):
                raise MarkError("the name of an action is one word in lower case")
        level, impact, does = min(impacts, default=(0, None, ""))
        impact = None if impact is None else Impact(-impact)
        return cls(tuple(must), tuple(prefer), impact, does, tuple(actions))


@dataclass(frozen=True)
class Wanted:
    """What the user allows and asks for on the command line."""

    names: tuple = ()
    labels: tuple = ()
    needs: tuple = ()
    impact: Impact = Impact.SAFE
    in_use_ok: tuple = ()

    def includes(self, place):
        device = place.device
        return (
            (not self.names or device.name in self.names)
            and set(self.labels) <= set(device.labels)
            and all(place.has(need) for need in self.needs)
        )

    def asks_for(self, place):
        """Tell whether the user asked for this receiver, not just for any place."""
        by_need = any(
            need.name == "receiver" and need.fits({"receiver": True}) for need in self.needs
        )
        return (place.device.name in self.names or by_need) and self.includes(place)


def choose(needs, places, wanted, now, set_aside):
    """Return the best place for a test, or raise NoPlace with the reasons.

    `set_aside` holds the devices that may not be used any more in this run, and
    why. If only those are left, there is no result: the test could have run.
    """
    if not places:
        raise NoPlace("there are no devices; describe them in devices.yaml")
    impact = needs.impact or Impact.SAFE
    if impact > wanted.impact:
        does = f" It says: {needs.does}" if needs.does else ""
        raise NoPlace(
            f"this test is {impact.text}; it only runs with --dut-impact={impact.text}.{does}"
        )

    others = {place.device.name: why for place in places if (why := other_system(needs, place))}
    fitting = [
        place
        for place in places
        if place.device.name not in others and all(place.has(need) for need in needs.must)
    ]
    without = [place.device.name for place in fitting if not place.receiver]
    refused, usable = {}, []
    for place in places:
        name = place.device.name
        if name in others:
            refused[name] = others[name]
        elif place not in fitting:
            missing = [
                need.text + (f" ({why})" if (why := place.why_not(need)) else "")
                for need in needs.must
                if not place.has(need)
            ]
            refused[name] = f"does not offer {', '.join(missing)}"
        elif reason := refusal(needs, impact, place, wanted, now, without):
            refused[name] = reason
        else:
            usable.append(place)

    best = [place for place in usable if place.device.name not in set_aside]
    if best:
        # max keeps the first of equals: the order of devices.yaml.
        return max(
            best,
            key=lambda place: (sum(place.has(need) for need in needs.prefer), not place.receiver),
        )
    for place in usable:
        refused[place.device.name] = f"set aside: {set_aside[place.device.name]}"
    reasons = "; ".join(
        f"{place.device.name}: {refused[place.device.name]}"
        for place in places  # in the order of the file
    )
    if usable:
        raise NoResult(Reason.UNHEALTHY, reasons, repeat=False)
    raise NoPlace(f"no place fits this test. {reasons}")


def other_system(needs, place):
    """Return why the system of this place is in the way, if so.

    A test that names no system was written for enigma2. On another one its paths and
    commands mean something else, so only the test itself can bring it there.
    """
    system = getattr(place, "system", None)
    if system is None or system.name == DEFAULT:
        return ""
    if any(need.name == "system" and need.sign == "=" for need in needs.must):
        return ""  # whether it is this one, `has` tells
    return f"runs {system.name}, and only a test with the need `system={system.name}` goes there"


def refusal(needs, impact, place, wanted, now, without):
    """Return why a place that offers everything still cannot be used, if so."""
    device = place.device
    if place.receiver and without and not wanted.asks_for(place):
        return (
            f"a receiver, and this test can do without ({', '.join(without)});"
            f" ask for it with --dut={device.name}"
        )
    if not wanted.includes(place):
        return "not chosen on the command line"
    if place.receiver and needs.impact is None:
        return "a receiver, and the test does not state its impact"
    if impact > device.impact:
        return f"allows {device.impact.text} tests only (`impact` in devices.yaml)"
    if forbidden := [action for action in needs.actions if action in device.forbidden]:
        return f"forbids {', '.join(forbidden)}"
    in_use = device.role == "in-use" or (device.role is None and place.receiver)
    if in_use and device.name not in wanted.in_use_ok:
        return f"in use; it takes your consent every time: --dut-allow-in-use={device.name}"
    if not device.is_open(now):
        windows = " and ".join(window.text for window in device.windows)
        return f"outside its time windows ({windows})"
    if place.missing:
        return f"the secret for {', '.join(place.missing)} has no value"
    return None
