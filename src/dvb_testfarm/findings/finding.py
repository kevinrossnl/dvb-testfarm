# SPDX-License-Identifier: GPL-2.0-or-later
"""A finding: an error that nobody reported yet, ready for a person to post.

Usage: python -m dvb_testfarm.findings FILE... [--newest] [--words FILE]

It prints every finding as text for an issue. It never sends anything. A finding
that does not follow the rules is not printed; it says what is missing. The files
are yours: keep them outside this repository. docs/findings.md has an example.
"""

import argparse
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml

from ..report.public import private_words

FULL_HASH = re.compile(r"[0-9a-f]{40}")
ROUNDS = 2  # an error that comes once can be chance

# Whose code it is, and the branch that counts as the newest version.
PROJECTS = {
    "openatv": ("https://github.com/openatv/enigma2", "master"),
    "openpli": ("https://github.com/OpenPLi/enigma2", "wrynose"),
    "openvix": ("https://github.com/OpenViX/enigma2", "Developer"),
    "openwebif": ("https://github.com/oe-alliance/OpenWebif", "main"),
    "ofgwrite": ("https://github.com/oe-alliance/ofgwrite", "5.0"),
}
STATES = ("candidate", "confirmed", "dropped")
SEVERITIES = ("crash in ordinary use", "crash on broken input", "wrong result", "blemish")
PRIVATE = {
    "an address in a network": re.compile(
        r"\b(?:10|127|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2,3}\b"
    ),
    "a home folder": re.compile(r"(?:/home/(?!root\b)|/Users/|[A-Z]:\\)\w+"),
    "an e-mail address": re.compile(r"[\w.+-]+@[\w-]+\.\w+"),
}


@dataclass
class Finding:
    title: str
    project: str
    commit: str  # the newest version, on which it was seen
    state: str
    what: str  # what happens
    steps: list = field(default_factory=list)
    also: dict = field(default_factory=dict)  # other projects with the same fault: commit
    expected: str = ""
    crash: str = ""  # the traceback, as short as it can be
    seen: dict = field(default_factory=dict)  # where, and in how many of how many rounds
    not_tested: str = ""
    cause: str = ""
    proposal: str = ""  # how it could be repaired, only if that is small
    diff: str = ""  # the same, for `git apply`; try it before you write it down
    severity: str = ""  # for ourselves, to choose what goes first
    searches: list = field(default_factory=list)  # what was searched, and what came out
    found_by: str = ""  # which test, widened in which way; for ourselves
    dropped: str = ""  # why it is no finding after all

    def commits(self):
        return {self.project: self.commit, **{name: str(hash) for name, hash in self.also.items()}}

    def problems(self, newest=None, words=()):
        """Return why this may not be called a finding, as a list."""
        if self.state == "dropped":
            return [] if self.dropped else ["dropped: say why"]
        problems = []
        if self.severity not in SEVERITIES:
            problems.append(f"severity: must be one of {', '.join(SEVERITIES)}")
        for name in ("title", "what", "steps", "expected", "not_tested"):
            if not getattr(self, name):
                problems.append(f"{name}: is missing")
        for name, commit in self.commits().items():
            where = "commit" if name == self.project else f"also.{name}"
            if name not in PROJECTS:
                known = ", ".join(PROJECTS)
                where = "project" if name == self.project else where
                problems.append(f"{where}: must be one of {known}")
            elif not FULL_HASH.fullmatch(commit):
                problems.append(f"{where}: must be a full hash of 40 characters")
            elif newest and newest.get(name, commit) != commit:
                last = newest[name][:12]
                problems.append(f"{name}: the newest version is {last} now; try it there again")
        if not self.seen:
            problems.append("seen: say where, such as {pc: 2 of 2}")
        for place, rounds in self.seen.items():
            count = re.fullmatch(r"(\d+) of (\d+)", str(rounds))
            if not count:
                problems.append(f"seen.{place}: write it as `2 of 2`")
        if max(map(times, self.seen.values()), default=0) < ROUNDS:
            problems.append(f"seen: do it at least {ROUNDS} times in one place")
        if not self.searches:
            problems.append("searches: look first whether somebody reported it already")
        for number, search in enumerate(self.searches):
            if not isinstance(search, dict) or not search.get("query") or "found" not in search:
                problems.append(f"searches[{number}]: must have `query` and `found`")
        for what, pattern in PRIVATE.items():
            if pattern.search(self.text()):
                problems.append(f"the text holds {what}")
        lower = self.text().lower()
        for word in words:
            if word.lower() in lower:
                problems.append(f"the text holds a private word of {len(word)} letters")
        return problems

    def text(self):
        """Return what a person can post, in the form these projects use."""
        seen = [f"- {place}: {rounds} times" for place, rounds in self.seen.items()]
        parts = [
            f"# {self.title}",
            f"**What happens**\n\n{self.what.strip()}",
            "**To reproduce**\n\n" + "\n".join(f"{n}. {s}" for n, s in enumerate(self.steps, 1)),
            f"**Expected**\n\n{self.expected.strip()}",
            "**Version**\n\n" + "\n".join(f"- {n}, commit {c}" for n, c in self.commits().items()),
        ]
        if self.crash:
            parts.append(f"**Crash log**\n\n```\n{self.crash.strip()}\n```")
        if self.cause:
            parts.append(f"**Cause**\n\n{self.cause.strip()}")
        if self.proposal:
            parts.append(f"**Possible fix**\n\n{self.proposal.strip()}")
        if self.diff:
            parts.append(f"```diff\n{self.diff.strip()}\n```")
        parts.append("**Tested**\n\n" + "\n".join(seen))
        parts.append(f"**Not tested**\n\n{self.not_tested.strip()}")
        return "\n\n".join(parts) + "\n"


def times(rounds):
    match = re.match(r"\d+", str(rounds))
    return int(match[0]) if match else 0


def read(path):
    """Read one finding from a YAML file."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: must be a mapping")
    known = {one.name for one in fields(Finding)}
    if unknown := sorted(set(data) - known):
        raise ValueError(f"{path}: unknown field {', '.join(unknown)}")
    if missing := [name for name in ("title", "project", "commit", "state") if name not in data]:
        raise ValueError(f"{path}: {', '.join(missing)} is missing")
    if data["state"] not in STATES:
        raise ValueError(f"{path}: state must be one of {', '.join(STATES)}")
    return Finding(**{**data, "commit": str(data["commit"])})


def newest(project):
    """Ask the project for the last commit on its main branch. This only reads."""
    address, branch = PROJECTS[project]
    done = subprocess.run(
        ["git", "ls-remote", address, f"refs/heads/{branch}"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if done.returncode or not done.stdout:
        raise OSError(f"cannot ask {address} for its newest version")
    return done.stdout.split()[0]


def main(arguments=None):
    parser = argparse.ArgumentParser(
        prog="python -m dvb_testfarm.findings",
        description="Print findings as text for an issue. Nothing is sent.",
    )
    parser.add_argument("files", nargs="+", metavar="FILE")
    parser.add_argument(
        "--newest", action="store_true", help="ask the projects what their newest version is"
    )
    parser.add_argument(
        "--words", metavar="FILE", help="words that must not be in the text, one on a line"
    )
    options = parser.parse_args(arguments)
    words = private_words([], Path.cwd())
    if options.words:
        words += Path(options.words).read_text(encoding="utf-8").split()
    states, wrong, commits = Counter(), 0, {}
    for path in options.files:
        try:
            finding = read(path)
        except (OSError, ValueError, yaml.YAMLError) as error:
            print(error, file=sys.stderr)
            wrong += 1
            continue
        states[finding.state] += 1
        if finding.state != "confirmed":
            continue
        if options.newest:
            for project in finding.commits():
                if project in PROJECTS and project not in commits:
                    commits[project] = newest(project)
        if problems := finding.problems(commits, words):
            wrong += 1
            print("\n".join(f"{path}: {problem}" for problem in problems), file=sys.stderr)
        else:
            print(finding.text())
    counts = ", ".join(f"{states[state]} {state}" for state in STATES)
    print(f"{counts}; {wrong} not as it should be", file=sys.stderr)
    return int(bool(wrong))
