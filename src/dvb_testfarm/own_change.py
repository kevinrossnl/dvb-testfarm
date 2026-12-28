# SPDX-License-Identifier: GPL-2.0-or-later
"""A change of enigma2 that is not published yet. docs/pc.md explains it.

A test, or a replay, asks for it where it would name a commit:

    2773339113+fix.diff          a published commit with a diff on top
    ~/src/enigma2@my-branch      a commit or branch of a clone on this computer

Both become the same thing: a published commit, which the recipe can fetch, and a diff.
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from .outcome import NoResult, Reason
from .own_plugin import git

HASH = "[0-9a-f]{7,40}"
DIFF = re.compile(rf"(?P<commit>{HASH})\+(?P<file>.+)")
CLONE = re.compile(r"(?P<clone>.+)@(?P<revision>[^@\s]+)")
PUBLISHED = re.compile(r"github\.com[:/]", re.IGNORECASE)


def trouble(detail):
    return NoResult(Reason.ERROR, detail, repeat=False)


def fingerprint(diff):
    return hashlib.sha256(diff).hexdigest()[:12]


def short(commit):
    """Return a commit as people read it. What was changed on top of it stays visible."""
    commit, plus, change = commit.partition("+")
    return f"{commit[:12]}{plus}{change}"


def without_paths(text):
    """Return the need or the argument of a replay without the names of files and folders."""
    name, sign, value = text.partition("enigma2.commit=")
    if not sign:
        name, value = "", text
    if found := DIFF.fullmatch(value):
        value = f"{found['commit']}+DIFF"
    elif found := CLONE.fullmatch(value):
        value = "CLONE@COMMIT"
    return name + sign + value


@dataclass(frozen=True)
class Change:
    """A published commit with a diff on top."""

    base: str  # a published commit, perhaps with a short name
    diff: bytes = b""
    commit: str | None = None  # the commit in the clone that this is, if there is one

    @property
    def fingerprint(self):
        return fingerprint(self.diff)

    def name(self, base):
        """Return how a build of it is called; `base` is the full hash."""
        return f"{base}+{self.fingerprint}" if self.diff else base


def is_change(text):
    return bool(DIFF.fullmatch(text) or CLONE.fullmatch(text))


def read(text):
    """Return the change that a text like those above asks for."""
    if found := DIFF.fullmatch(text):
        return Change(found["commit"], read_diff(found["file"]))
    found = CLONE.fullmatch(text)
    return from_clone(found["clone"], found["revision"])


def read_diff(name):
    try:
        diff = Path(name).expanduser().read_bytes()
    except OSError as error:
        raise trouble(f"cannot read the diff {name}: {error.strerror}") from None
    if not diff.strip():
        raise trouble(f"the diff {name} is empty")
    return diff


def commit_of(clone, revision):
    """Return the full hash of a commit or branch in a clone."""
    folder = Path(clone).expanduser()
    if not folder.is_dir() or git(folder, "rev-parse", "--git-dir") is None:
        raise trouble(f"{clone} is not a clone of enigma2")
    wanted = f"{revision}^{{commit}}"
    found = git(folder, "rev-parse", "--verify", "--quiet", "--end-of-options", wanted)
    if found is None:
        raise trouble(f"git does not know {revision} in {clone}")
    return found.decode().split()[-1]


def from_clone(clone, revision):
    folder, commit = Path(clone).expanduser(), commit_of(clone, revision)
    # What GitHub has, as far as this clone knows. Without a remote there: what any remote has.
    remotes = (git(folder, "config", "--get-regexp", r"^remote\..*\.url$") or b"").decode()
    names = [
        line.split()[0].removeprefix("remote.").removesuffix(".url")
        for line in remotes.splitlines()
        if PUBLISHED.search(line)
    ]
    known = [f"--remotes={name}" for name in names] or ["--remotes"]
    own = git(folder, "rev-list", commit, "--not", *known)
    line = git(folder, "rev-list", "--first-parent", commit)
    if own is None or line is None:
        raise trouble(f"git cannot read the history in {clone}")
    own = set(own.split())
    base = next((found.decode() for found in line.split() if found not in own), None)
    if base is None:
        raise trouble(
            f"{clone} has no published commit before {revision}; fetch a branch of enigma2 from"
            " GitHub in it first"
        )
    diff = git(
        folder,
        "diff-tree",
        "-p",
        "--binary",
        "--full-index",
        "--no-renames",
        "--no-textconv",
        "--no-ext-diff",
        base,
        commit,
    )
    if diff is None:
        raise trouble(f"git cannot compare {revision} with {base} in {clone}")
    return Change(base, diff, commit)
