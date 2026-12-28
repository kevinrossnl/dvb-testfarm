# SPDX-License-Identifier: GPL-2.0-or-later
"""Search in which version of enigma2 a fault began, or disappeared.

Usage: python -m dvb_testfarm.search OLD..NEW TEST... [options of pytest]

OLD and NEW are commits. One of them must pass the tests and the other one must
fail. The tests then run on a version halfway, again and again, until two versions
next to each other are left. Only the main line counts: what a merge brought in is
one version, the merge.

A version without a result says nothing, for example because it does not build or
because a control fails. It counts neither as passed nor as failed.

Exit status: 0 found; 1 not found; otherwise the exit status of pytest.
"""

import json
import re
import sys
import tarfile
from dataclasses import dataclass
from io import BytesIO

import pytest

from .outcome import NoResult, Outcome
from .places import pc
from .replay import CONTROL, HASH, NOTHING

RANGE = re.compile(rf"(?P<old>{HASH})\.\.(?P<new>{HASH})")
PASSED, FAILED, UNKNOWN = Outcome.PASSED, Outcome.FAILED, Outcome.NO_RESULT

# These lines go behind the recipe of the place, which has the source of enigma2.
LISTING = b"""
FROM source AS listing
COPY changes.py /
COPY --from=recipes versions.py /
ARG OLD
ARG NEW
RUN python3 /versions.py /src "$OLD" "$NEW" >/versions.json

FROM scratch AS versions
COPY --from=listing /versions.json /
"""


@dataclass(frozen=True)
class Version:
    commit: str
    date: str = ""
    title: str = ""

    def __str__(self):
        return f"{self.commit[:12]}  {self.date}  {self.title}".rstrip()


# The search itself


def furthest(low, high, unknown):
    """Return the version furthest from all that were tried; None if there is none left.

    That is the middle, until a version there has no result. Those next to it
    often have none for the same reason, so then it goes further away.
    """
    tried = [low, high, *(number for number in unknown if low < number < high)]
    left = [number for number in range(low + 1, high) if number not in unknown]
    distances = [min(abs(number - other) for other in tried) for number in left]
    return left[distances.index(max(distances))] if left else None


def narrow(first, last, count, ask):
    """Return the numbers of the last version like `first`, and the next one like `last`.

    `first` and `last` are the outcomes of version 0 and version `count - 1`. `ask`
    returns the outcome of a version by its number.
    """
    low, high, unknown = 0, count - 1, set()
    while (number := furthest(low, high, unknown)) is not None:
        outcome = ask(number)
        if outcome == first:
            low = number
        elif outcome == last:
            high = number
        else:
            unknown.add(number)
    return low, high


# One version


class At:
    """The plugin for pytest that runs every test with a `dut` on one version."""

    def __init__(self, commit):
        self.commit = commit
        self.controls = {}  # by the name of a test
        self.outcomes = {}
        self.messages = {}
        self.wrong = None  # the commit that ran, if it was another one
        self.places = {}
        self.place = None  # the name of the one that was used

    @pytest.hookimpl(trylast=True)  # after -k and the like
    def pytest_collection_modifyitems(self, items):
        for item in items:
            if "dut" in getattr(item, "fixturenames", ()):
                item.add_marker(pytest.mark.dut(f"{pc.COMMIT}={self.commit}"))
                self.controls[item.nodeid] = hasattr(item.function, CONTROL)
                self.outcomes[item.nodeid] = NOTHING

    def pytest_runtest_logreport(self, report):
        if report.nodeid not in self.outcomes:
            return
        properties = dict(report.user_properties)
        self.outcomes[report.nodeid] = properties.get("dut.outcome", NOTHING)
        self.place = properties.get("dut.place", self.place)
        ran = properties.get("dut.commit")
        if ran and not ran.startswith(self.commit):
            self.wrong = ran
        if not report.passed and report.nodeid not in self.messages:
            crash = getattr(report.longrepr, "reprcrash", None)
            reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else report.longrepr
            self.messages[report.nodeid] = crash.message if crash else str(reason)

    def pytest_sessionfinish(self, session):
        from .plugin import get_farm

        if self.outcomes:
            self.places = {place.device.name: place for place in get_farm(session.config).places}

    def verdict(self):
        """Return the outcome of this version, and why."""
        if self.wrong:
            return UNKNOWN, f"another commit ran: {self.wrong[:12]}"
        for name, outcome in self.outcomes.items():
            if outcome not in (PASSED, FAILED):
                return UNKNOWN, self.messages.get(name, f"{name}: {outcome}")
        for name, outcome in self.outcomes.items():
            if self.controls[name] and outcome == FAILED:
                return UNKNOWN, f"the control fails: {self.messages[name]}"
        failed = [name for name, outcome in self.outcomes.items() if outcome == FAILED]
        return (FAILED, self.messages[failed[0]]) if failed else (PASSED, "")


class Stopped(Exception):
    """pytest did not run the tests; it has said why."""


class Search:
    def __init__(self, options):
        self.options = options
        self.found = {}  # commit: (outcome, why)
        self.place = None

    def ask(self, version):
        """Run the tests on a version and return the outcome."""
        print(f"\nTesting {version}", flush=True)
        at = At(version.commit)
        quiet = ["-W", "ignore::pytest.PytestAssertRewriteWarning"]
        status = pytest.main([*quiet, *self.options], plugins=[at])
        if status not in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED):
            raise Stopped(status)
        if all(at.controls.values()):
            print("no test here can find something: none has a `dut` and is no control")
            raise Stopped(pytest.ExitCode.USAGE_ERROR)
        self.place = self.place or at.places.get(at.place)
        self.found[version.commit] = at.verdict()
        return self.found[version.commit][0]

    def versions(self, old, new):
        """Return all versions from old up to new."""
        made = getattr(self.place, "made", None)
        if made is None:
            raise LookupError("only a place of the kind pc can search in versions")
        files = made.docker_build(
            "versions",
            "--output=-",
            f"--build-arg=OLD={old}",
            f"--build-arg=NEW={new}",
            more=LISTING,
        )
        with tarfile.open(fileobj=BytesIO(files)) as archive:
            found = json.load(archive.extractfile("versions.json"))
        if len(found) < 2:
            raise LookupError(f"{old} is not a version before {new} on the same line")
        return [Version(*entry) for entry in found]

    def table(self, versions):
        """Return what every tested version did, the oldest first."""
        lines = []
        for version in versions:
            if version.commit in self.found:
                outcome, why = self.found[version.commit]
                lines.append(f"{outcome:9}  {version}")
                if why:
                    lines.append(f"{'':11}{why.strip().splitlines()[0]}")
        return "\n".join(lines)


def conclusion(versions, low, high, first):
    """Say what the search found."""
    what = "began" if first == PASSED else "disappeared"
    between = high - low - 1
    if not between:
        return (
            f"The fault {what} in\n  {versions[high]}\nThe version before it is\n  {versions[low]}"
        )
    return (
        f"The fault {what} after\n  {versions[low]}\nand not later than\n  {versions[high]}\n"
        f"Of {between} between them there is no result."
    )


def search(old, new, options):
    """Search between two commits, and return whether it was found."""
    run = Search(options)
    first = run.ask(Version(old))
    versions = run.versions(old, new)
    run.found[versions[0].commit] = run.found.pop(old)  # now with its full hash
    last = run.ask(versions[-1])
    try:
        if UNKNOWN in (first, last):
            print("\nNOT FOUND  the search needs a result at both ends")
            return False
        if first == last:
            print(f"\nNOT FOUND  both ends {first}, so there is nothing to search for")
            return False
        steps = (len(versions) - 1).bit_length()
        print(f"\n{len(versions)} versions, so about {steps} more to test")
        low, high = narrow(first, last, len(versions), lambda number: run.ask(versions[number]))
        print(f"\nFOUND  {conclusion(versions, low, high, first)}")
        return True
    finally:
        print(f"\n{run.table(versions)}")


def main(arguments):
    if not arguments or arguments[0] in ("-h", "--help"):
        print(__doc__.strip())
        return pytest.ExitCode.OK if arguments else pytest.ExitCode.USAGE_ERROR
    match = RANGE.fullmatch(arguments[0])
    if match is None:
        print(f"not two commits as OLD..NEW: {arguments[0]}", file=sys.stderr)
        return pytest.ExitCode.USAGE_ERROR
    try:
        return int(not search(match["old"], match["new"], arguments[1:]))
    except Stopped as stopped:
        return stopped.args[0]
    except (LookupError, NoResult) as error:
        print(f"\nNOT FOUND  {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
