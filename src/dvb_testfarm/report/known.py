# SPDX-License-Identifier: GPL-2.0-or-later
"""Known deviations: failures that are described somewhere, so that new ones stand out."""

import json
import re
from pathlib import Path

import pytest
import yaml

from ..config import Loader

REQUIRED = ("message", "reference")
OPTIONAL = ("kind", "model", "image")
SUBJECTS = ("test", "log")  # an entry is about one of these
ONLY_LOG = ("container",)


def read_known(path):
    """Read the list. A message about a mistake names the field, not the value."""
    try:
        data = yaml.load(Path(path).read_text(encoding="utf-8"), Loader)  # a SafeLoader
    except (OSError, UnicodeDecodeError) as error:
        reason = getattr(error, "strerror", None) or "not UTF-8 text"
        raise pytest.UsageError(f"--dut-known: cannot read {path}: {reason}") from None
    except (yaml.YAMLError, ValueError) as error:
        mark = getattr(error, "problem_mark", None)
        where = f", line {mark.line + 1}" if mark else ""
        raise pytest.UsageError(f"{path}{where}: this is not valid YAML") from None
    data = [] if data is None else data
    if not isinstance(data, list):
        raise pytest.UsageError(f"{path}: must be a list")
    for index, entry in enumerate(data):
        problem = wrong(entry)
        if problem:
            raise pytest.UsageError(f"{path}: [{index}]{problem}")
    return data


def wrong(entry):
    if not isinstance(entry, dict):
        return " must be a mapping"
    if sum(name in entry for name in SUBJECTS) != 1:
        return ": must have either `test` or `log`"
    for name in REQUIRED:
        if name not in entry:
            return f".{name}: is missing"
    fields = SUBJECTS + REQUIRED + OPTIONAL + (ONLY_LOG if "log" in entry else ())
    for name, value in entry.items():
        if name not in fields:
            return f": unknown field; known: {', '.join(fields)}"
        if not isinstance(value, str) or not value.strip():
            return f".{name}: must be text"
    if not entry["message"].strip("* "):
        return ".message: fits every failure, also a new one; say what goes wrong"
    return ""


def fits(text, pattern):
    """Tell whether a text fits; only * is special, and it also fits line ends."""
    parts = ".*".join(map(re.escape, pattern.strip().split("*")))
    return re.fullmatch(parts, text.strip(), re.DOTALL) is not None


def find(case, known):
    """Return the entries for a failed test; none unless they explain all that went wrong."""
    here = [
        entry
        for entry in known
        if "test" in entry
        and fits(case.test, entry["test"])
        and all(fits(getattr(case, name), entry[name]) for name in OPTIONAL if name in entry)
    ]
    found = []
    for message in case.messages:
        entry = next((entry for entry in here if fits(message, entry["message"])), None)
        if entry is None:
            return []
        if entry not in found:
            found.append(entry)
    return found


def reference_of(log, message, known, **where):
    """Return where an error in a log is described, or an empty text."""
    for entry in known:
        if (
            "log" in entry
            and fits(log, entry["log"])
            and fits(message, entry["message"])
            and all(
                fits(where.get(name) or "", entry[name])
                for name in OPTIONAL + ONLY_LOG
                if name in entry
            )
        ):
            return entry["reference"]
    return ""


def proposal(case):
    """Return an entry for a new failure. A person decides whether to use it."""
    lines = (case.messages[0] if case.messages else "").strip().splitlines()
    message = f"{lines[0] if lines else ''}*"
    return (
        f"- test: {json.dumps(case.test)}\n"
        f"  message: {json.dumps(message)}\n"
        "  reference:   # where this is described; required\n"
    )


def log_proposal(error):
    """Return an entry for a new error in a log."""
    return (
        f"- log: {json.dumps(error.log)}\n"
        f"  message: {json.dumps(error.message)}\n"
        "  reference:   # where this is described; required\n"
    )
