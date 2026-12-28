# SPDX-License-Identifier: GPL-2.0-or-later
"""The public version of a round: without anything that belongs to one household.

It is built from what may be shown, not by removing what may not. Only what is
named here goes in; pictures, whole logs and printed output never do.
"""

import dataclasses
import getpass
import re
import shlex
import socket
from pathlib import Path

from ..logs import Cleaner
from ..outcome import Outcome
from ..own_change import short, without_paths
from .cases import Case, Round, plural, relevant

COMMON = {"root", "user", "runner", "localhost"}
SHORTEST = 3
ADDRESS = re.compile(r"[\d.]+|.*:.*")
KNOWN_HOSTS = re.compile(r"https://(github\.com|gitlab\.com|codeberg\.org)/[^\s\"'<>?#@]+")
NOWHERE = "no place fits this test"


class NameCleaner(Cleaner):
    """For names and versions. A long name of a test is no key."""

    PATTERNS = Cleaner.PATTERNS[:-1]


def private_words(devices, rootpath):
    """Return the names that belong to these devices and to this computer."""
    words = {str(rootpath), rootpath.name, socket.gethostname(), str(Path.home())}
    try:
        words.add(getpass.getuser())
    except (KeyError, OSError):  # a user without a name
        pass
    for device in devices:
        if device.name != device.kind:  # a pc that is called pc
            words.add(device.name)
        if device.address:
            words.add(device.address)
            if not ADDRESS.fullmatch(device.address):
                words.add(device.address.partition(".")[0])
        words.update(map(str, device.settings.get("private_words", ())))
        words.add(str(device.settings.get("owner", "")))
    words = {word for word in words if len(word) >= SHORTEST and word.lower() not in COMMON}
    # The longest first, or a part of a name could stay behind.
    return sorted(words, key=lambda word: (-len(word), word))


def make_public(round, words):
    text, name = Cleaner(words).clean, NameCleaner(words).clean
    notes = [
        "This is the public version. Names, addresses, pictures and whole logs are left out."
        " Read it before you share it."
    ]
    return Round(
        started=round.started,
        seconds=round.seconds,
        tool=round.tool,
        cases=[public_case(case, text, name) for case in round.cases],
        errors=[(name(where), "") for where, _ in round.errors],
        not_run=[name(test) for test in round.not_run],
        notes=notes,
        log_errors=[public_error(error, text, name) for error in round.log_errors],
        unread_logs=[(public_where(where, "", name), "") for where, _ in round.unread_logs],
        public=True,
    )


def public_where(where, model, name):
    """Return a word for a device or a container; their names are private."""
    return "a container" if where.startswith("container ") else name(model) or "a device"


def public_error(error, text, name):
    return dataclasses.replace(
        error,
        where=public_where(error.where, error.model or error.kind, name),
        log=name(error.log),
        message=text(error.message),
        reference=error.reference and (public_reference(error.reference, text) or "described"),
        kind=name(error.kind),
        model=name(error.model),
    )


def public_reference(reference, text):
    """Return the address of a page that anybody can know, or an empty text."""
    if KNOWN_HOSTS.fullmatch(reference) and not name_words(reference, text):
        return reference
    return ""


def public_case(case, text, name):
    failed = case.outcome == Outcome.FAILED
    evidence = [
        {**one, "text": text(one["text"])}
        if one["is"] == "step"
        else {**one, "name": text(one["name"]), "unit": text(one["unit"])}
        for one in case.evidence
        if one["is"] in ("step", "measurement")
    ]
    pictures = sum(len(one["parts"]) for one in case.of("pictures"))
    left_out = [
        plural(count, noun)
        for count, noun in (
            (pictures, "picture"),
            (len(case.all_logs), "whole log"),
            (len(case.of("comparison")), "comparison"),
            (int(bool(case.remarks)), "remark"),
        )
        if count
    ]
    test = name(case.test)
    reference = public_reference(case.reference, text)
    expected = text(case.expected)
    if case.reference:
        expected = "a known deviation" + (f": {reference}" if reference else "")
    return Case(
        test=test,
        outcome=case.outcome,
        reason=public_reason(case, text),
        seconds=case.seconds,
        kind=name(case.kind),
        system=name(case.system),
        model=name(case.model),
        receiver=case.receiver,
        impact=case.impact,
        version=name(case.version),
        commit=name(short(case.commit)),
        image=name(case.image),
        drivers=name(case.drivers),
        others={
            name(key): name(short(value) if key.endswith(".commit") else value)
            for key, value in case.others.items()
        },
        needs=[name(without_paths(need)) for need in case.needs],
        messages=[text(message) for message in case.messages] if failed else [],
        # The lines are chosen from the clean text: a word can be cut off otherwise.
        logs=[(name(log), relevant(text(lines))) for log, lines in case.all_logs] if failed else [],
        evidence=evidence,
        command=public_command(case.command, test, name),
        expected=expected,
        reference=reference,
        counts=case.counts,
        left_out=left_out,
    )


def public_command(command, test, name):
    """Return the command without its options: they name the devices and folders."""
    words = shlex.split(command)
    if words[:2] == ["python", "-m"]:  # a replay: the module, the commit and the file
        words[3:4] = [without_paths(word) for word in words[3:4]]
        return name(shlex.join(words[:5]))
    return f"pytest {shlex.quote(test)}"


def name_words(address, text):
    """Tell whether an address holds a private word."""
    path = address.partition("://")[2].replace("/", " ")
    return text(path) != path


def public_reason(case, text):
    """Return why there is no outcome, without who uses a device and when."""
    if case.outcome == Outcome.NO_RESULT:
        return case.reason.partition(":")[0]
    if case.reason.startswith(NOWHERE):
        needs = (
            f"; the test needs {', '.join(map(without_paths, case.needs))}" if case.needs else ""
        )
        return text(f"no suitable device was available{needs}")
    return text(case.reason)
