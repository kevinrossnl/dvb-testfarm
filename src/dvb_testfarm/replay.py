# SPDX-License-Identifier: GPL-2.0-or-later
"""Run a test on the version before a commit and on the version after it.

Usage: python -m dvb_testfarm.replay COMMIT TEST... [options of pytest]

A test proves something about a commit when it fails without the commit and
passes with it. pytest runs the tests; this module only adds the two versions to
every test with a `dut`, and shows the outcomes next to each other.

COMMIT is a commit of enigma2, or of a plugin that the place can add to it:
openwebif.commit=14d72bec. The rest is the same in both versions.

A change of enigma2 that is not published: COMMIT+FILE compares a published commit
with the same commit and the diff in FILE. CLONE@COMMIT takes a commit or branch from
a clone on this computer: ~/src/enigma2@my-branch.

BASE..COMMIT compares with another version than the one before the commit, such as
where a branch of several commits began.

Exit status: 0 every test failed before and passed after (a control: passed both
times); 1 something else happened; otherwise the exit status of pytest.
"""

import re
import sys
from dataclasses import dataclass, field

import pytest

from . import own_change
from .outcome import NoResult, Outcome

BEFORE, AFTER = VERSIONS = ("before", "after")
HASH = "[0-9a-f]{7,40}"
ENIGMA2 = "enigma2"
COMMIT = re.compile(
    rf"((?P<project>[a-z][a-z0-9_-]*)\.commit=)?((?P<base>{HASH})\.\.)?(?P<commit>{HASH})"
)
CONTROL = "_dut_control"
NOTHING = "not run"


def control(test):
    """Mark a test that must pass in both versions.

    A control shows that the version before the commit works, apart from the
    fault. Without one, a test that always fails there looks like a proof.
    """
    setattr(test, CONTROL, True)
    return test


@dataclass
class Pair:
    """The outcomes of one test in both versions."""

    control: bool
    outcomes: dict = field(default_factory=lambda: dict.fromkeys(VERSIONS, NOTHING))
    commits: dict = field(default_factory=dict)
    messages: dict = field(default_factory=dict)
    kept: dict = field(default_factory=dict)  # by the version before, see both.py

    def problem(self, commit, base="", diff=None):
        """Return why this is not what a replay should show; None if it is.

        `diff` is the fingerprint of the diff that belongs on the commit.
        """
        for version in VERSIONS:
            if self.outcomes[version] not in (Outcome.PASSED, Outcome.FAILED):
                return f"proves nothing: {self.outcomes[version]} {version} the commit"
            if not self.commits.get(version):
                return f"proves nothing: the commit {version} is not known"
        if self.commits[BEFORE] == self.commits[AFTER]:
            return "proves nothing: both ran on the same commit"
        if not (self.commits[AFTER].startswith(commit) and self.commits[BEFORE].startswith(base)):
            return "proves nothing: ran on another commit"
        if diff and self.commits[AFTER].partition("+")[2] != diff:
            return "proves nothing: ran with another diff"
        if self.outcomes[AFTER] != Outcome.PASSED:
            return "still fails after the commit"
        if self.control and self.outcomes[BEFORE] != Outcome.PASSED:
            return "the control fails before the commit"
        if not self.control and self.outcomes[BEFORE] != Outcome.FAILED:
            return "does not notice the commit"
        return None


class Replay:
    """The plugin for pytest that runs every test twice."""

    def __init__(self, commit, project=ENIGMA2, base=None, asked=None, clone="", diff=""):
        self.commit = commit
        self.clone = clone  # where both commits are
        self.diff = diff  # a file with what belongs on the commit
        self.fingerprint = diff and own_change.fingerprint(own_change.read_diff(diff))
        if diff:
            base = commit
        self.base = base
        self.asked = asked or commit  # how to ask for the same again
        self.need = f"{project}.commit"
        # Where a place says which commit it ran; that of enigma2 has no name in front.
        self.property = "dut.commit" if project == ENIGMA2 else f"dut.{self.need}"
        self.pairs = {}
        self.tests = {}  # the name of a test in pytest -> (pair, version)

    @pytest.hookimpl(tryfirst=True)  # so that the version is the first word between the brackets
    def pytest_generate_tests(self, metafunc):
        if "dut" not in metafunc.fixturenames:
            return
        metafunc.fixturenames.append("dut_version")
        revisions = {BEFORE: self.base or f"{self.commit}^", AFTER: self.commit}
        if self.clone:
            revisions = {name: f"{self.clone}@{one}" for name, one in revisions.items()}
        if self.diff:
            revisions[AFTER] += f"+{self.diff}"
        metafunc.parametrize(
            "dut_version",
            [
                pytest.param(version, id=version, marks=pytest.mark.dut(f"{self.need}={revision}"))
                for version, revision in revisions.items()
            ],
        )

    @pytest.hookimpl(trylast=True)  # after -k and the like
    def pytest_collection_modifyitems(self, items):
        for item in items:
            version = getattr(item, "callspec", None) and item.callspec.params.get("dut_version")
            if version is None:
                continue
            name = re.sub(rf"\[{version}(-|\])", lambda m: "[" if m[1] == "-" else "", item.nodeid)
            pair = self.pairs.setdefault(name, Pair(hasattr(item.function, CONTROL)))
            self.tests[item.nodeid] = pair, version

    def pytest_runtest_logreport(self, report):
        if report.nodeid not in self.tests:
            return
        pair, version = self.tests[report.nodeid]
        properties = dict(report.user_properties)
        pair.outcomes[version] = properties.get("dut.outcome", NOTHING)
        pair.commits[version] = properties.get(self.property)
        if not report.passed and version not in pair.messages:
            crash = getattr(report.longrepr, "reprcrash", None)
            if isinstance(report.longrepr, tuple):  # skipped: file, line, reason
                pair.messages[version] = report.longrepr[2]
            else:
                pair.messages[version] = crash.message if crash else str(report.longrepr)

    def problems(self):
        """Return why this run is not a proof, as a list."""
        problems = [
            f"{name}: {problem}"
            for name, pair in self.pairs.items()
            if (problem := pair.problem(self.commit, self.base or "", self.fingerprint))
        ]
        if all(pair.control for pair in self.pairs.values()):
            problems.append("no test here can prove something: none has a `dut` and is no control")
        return problems

    def table(self):
        """Return the outcomes, one line for every test, with the commit at each."""
        rows = [("", BEFORE, AFTER)]
        for name, pair in self.pairs.items():
            cells = [name + (" (control)" if pair.control else "")]
            for version in VERSIONS:
                commit = pair.commits.get(version) or "unknown"
                cells.append(f"{pair.outcomes[version]} at {own_change.short(commit)}")
            rows.append(cells)
        widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
        lines = [
            "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
            for row in rows
        ]
        for name, pair in self.pairs.items():
            for version, message in pair.messages.items():
                lines += ["", f"{name}, {pair.outcomes[version]} {version}:"]
                lines += [f"  {line}" for line in message.strip().splitlines()]
        return "\n".join(lines)


def read(text):
    """Return the replay that the first argument asks for, or None if it cannot be read."""
    if match := COMMIT.fullmatch(text):
        return Replay(match["commit"], match["project"] or ENIGMA2, match["base"], text)
    if match := own_change.DIFF.fullmatch(text):
        return Replay(match["commit"], asked=text, diff=match["file"])
    if match := own_change.CLONE.fullmatch(text):
        clone, (old, dots, new) = match["clone"], match["revision"].rpartition("..")
        # A branch can move on while the tests run, so both are looked up now.
        base = own_change.commit_of(clone, old if dots else f"{new}^")
        return Replay(own_change.commit_of(clone, new), base=base, asked=text, clone=clone)
    return None


def main(arguments):
    if not arguments or arguments[0] in ("-h", "--help"):
        print(__doc__.strip())
        return pytest.ExitCode.OK if arguments else pytest.ExitCode.USAGE_ERROR
    commit, *rest = arguments
    try:
        replay = read(commit)
    except NoResult as error:
        print(error.detail, file=sys.stderr)
        return pytest.ExitCode.USAGE_ERROR
    if replay is None:
        print(f"not the hash of a commit: {commit}", file=sys.stderr)
        return pytest.ExitCode.USAGE_ERROR
    # Running this module has imported the package already. pytest warns about that,
    # but there is no assert in it that a test needs.
    quiet = ["-W", "ignore::pytest.PytestAssertRewriteWarning"]
    status = pytest.main([*quiet, *rest], plugins=[replay])
    if status not in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED):
        return status  # stopped, or nothing ran: pytest has said why
    problems = replay.problems()
    print(f"\nReplay of {commit}\n\n{replay.table()}\n")
    for problem in problems:
        print(f"NOT PROVEN  {problem}")
    if not problems:
        print("PROVEN  fails without the commit, passes with it")
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
