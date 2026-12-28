# SPDX-License-Identifier: GPL-2.0-or-later
"""List the versions of enigma2 between two commits, for dvb_testfarm.search.

Usage: versions.py REPOSITORY OLD NEW

It prints JSON: the full hash, the date and the title of every version on the main
line, from OLD up to and including NEW. The list is empty if OLD is not on it.
"""

import json
import sys

sys.path.insert(0, "/")  # where the Dockerfile puts changes.py
from changes import Repository  # noqa: E402


def versions(repository, old, new):
    old, new = repository.commit(old), repository.commit(new)
    log = repository.git("log", "--first-parent", "--format=%H%x00%cs%x00%s", new).stdout
    line = [entry.split("\0") for entry in log.decode(errors="replace").splitlines()]
    place = next((number for number, entry in enumerate(line) if entry[0] == old), None)
    return [] if place is None else line[place::-1]


if __name__ == "__main__":
    print(json.dumps(versions(Repository(sys.argv[1]), *sys.argv[2:])))
