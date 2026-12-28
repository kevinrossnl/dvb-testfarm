# SPDX-License-Identifier: GPL-2.0-or-later
"""The Python files of one commit of enigma2, to put in the image of a receiver.

They come from a clone of enigma2 on this computer. The files are those that the
commit changes, as they are in the version that the test asks for. So `HASH^` and
`HASH` give the same files, before and after the commit; all others stay those of
the image. A commit that changes more than Python needs a whole build.
"""

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

PYTHON_FOLDER = "/usr/lib/enigma2/python"
REVISION = re.compile(r"[0-9a-f]{7,40}(\^|~[0-9]{1,4})?")
PYTHON = re.compile(r"lib/python/(?P<path>.+\.py)")
# What does not change how enigma2 behaves.
LEFT_OUT = re.compile(r"(\.github|doc|doxy|tests|po)/.*|(.*/)?(\.gitignore|[^/]+\.md)")


class CommitError(Exception):
    """This commit cannot be put in an image; the message says why."""


@dataclass(frozen=True)
class Version:
    commit: str
    files: dict  # {path on the receiver: bytes, or None when the version has no such file}


def git(folder, *command):
    done = subprocess.run(["git", "-C", str(folder), *command], capture_output=True)
    if done.returncode:
        lines = done.stderr.decode(errors="replace").strip().splitlines()
        raise CommitError(f"git {command[0]}: {lines[-1] if lines else done.returncode}")
    return done.stdout


def find(source, revision):
    """Return the Version of enigma2 that `revision` names, from the clone `source`."""
    if not REVISION.fullmatch(revision):
        raise CommitError(f"not a commit: {revision!r}")
    if not Path(source, ".git").exists():
        raise CommitError("the setting `enigma2_source` must name a clone of enigma2")
    name = re.match("[0-9a-f]+", revision)[0]
    try:
        commit = git(source, "rev-parse", "--verify", f"{revision}^{{commit}}").decode().strip()
    except CommitError:
        raise CommitError(f"commit {revision} is not in the clone; run git fetch there") from None
    changed = git(source, "diff-tree", "-r", "-z", "--no-renames", "--name-only", f"{name}^", name)
    files, other = {}, []
    for path in filter(None, changed.decode().split("\0")):
        if match := PYTHON.fullmatch(path):
            place = f"{PYTHON_FOLDER}/{match['path'].replace('/src_py/', '/')}"
            exists = git(source, "ls-tree", "--name-only", commit, "--", path)
            files[place] = git(source, "cat-file", "blob", f"{commit}:{path}") if exists else None
        elif not LEFT_OUT.fullmatch(path):
            other.append(path)
    if other:
        raise CommitError(
            f"commit {name} changes more than Python, which needs a build: {', '.join(other[:5])}"
        )
    if not files:
        raise CommitError(f"commit {name} changes no Python of enigma2")
    return Version(commit, files)
