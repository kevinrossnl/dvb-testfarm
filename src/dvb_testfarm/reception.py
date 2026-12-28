# SPDX-License-Identifier: GPL-2.0-or-later
"""Which signal is connected to a device: the properties `signal.*` in devices.yaml.

A tuner says nothing about what hangs on it, and nobody can see that from a distance. So
the owner writes it down, and a test asks for it: `signal.satellite=19.2E`. What is not
written down is not there, and the test is skipped. docs/recording.md explains it.

(This module is not called `signal`: Python has one with that name.)
"""

import re

PREFIX = "signal."
POSITION = re.compile(r"(\d{1,3}\.\d)[EW]")
SWITCHES = ("22khz", "diseqc-1.0", "diseqc-1.1", "unicable", "jess", "motor")
ANTENNA = ("dvb-t", "dvb-t2")


def satellite(value):
    match = POSITION.fullmatch(value) if isinstance(value, str) else None
    return bool(match) and float(match[1]) <= 180


KINDS = {
    "satellite": (satellite, "a position such as 19.2E, or a list of those"),
    "cable": (lambda value: False, "true or false"),
    "antenna": (lambda value: value in ANTENNA, f"one or more of {', '.join(ANTENNA)}"),
    "switch": (lambda value: value in SWITCHES, f"one or more of {', '.join(SWITCHES)}"),
}


def problem(name, value):
    """Return what is wrong with a property of a device; None if nothing is.

    `false` says that nothing is connected; that is the same as leaving it out.
    """
    if not name.startswith(PREFIX):
        return None
    kind = name.removeprefix(PREFIX)
    if kind not in KINDS:
        return f"unknown signal; known: {', '.join(PREFIX + known for known in KINDS)}"
    fits, what = KINDS[kind]
    if value is False or (kind == "cable" and value is True):
        return None
    values = value if isinstance(value, list) else [value]
    if values and all(fits(each) for each in values):
        return None
    return f"must be {what}"
