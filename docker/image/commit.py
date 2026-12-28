# SPDX-License-Identifier: GPL-2.0-or-later
"""Collect the files that one commit of enigma2 changes, for use in an image.

Usage: commit.py REPOSITORY OUTPUT REVISION

REVISION is a commit, or one before it: `HASH`, `HASH^` or `HASH~3`. The files
are those that HASH changes, and those that differ between it and REVISION, as
they are at REVISION. So `HASH^` and `HASH` give the same files, in the version
before and after the commit.

OUTPUT gets what changes.py gives: `version.json` and `files/`. Only Python can
be replaced in an image; `needs_build` lists what cannot.
"""

import json
import re
import sys
from pathlib import Path

from changes import LEFT_OUT, Repository, installed


def existing(repository, commit, paths):
    """Return which of these paths exist in a commit."""
    found = repository.git("ls-tree", "-z", "--name-only", commit, "--", *paths)
    return set(found.stdout.decode().split("\0")) & set(paths)


def main(source, output, revision):
    repository, output = Repository(source), Path(output)
    name = re.match("[0-9a-f]+", revision)[0]
    commit = repository.commit(revision)
    named = repository.commit(name)
    changed = repository.differences(repository.commit(f"{name}^"), named)
    changed |= repository.differences(commit, named)

    present = existing(repository, commit, changed)
    result = {"commit": commit, "python": {}, "left_out": [], "needs_build": []}
    for path in sorted(changed):
        if place := installed(path):
            result["python"][place] = "M" if path in present else "D"
            if path in present:
                target = output / "files" / place
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(repository.content(commit, path))
        else:
            result["left_out" if LEFT_OUT.fullmatch(path) else "needs_build"].append(path)
    output.mkdir(parents=True, exist_ok=True)
    (output / "version.json").write_text(json.dumps(result, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
