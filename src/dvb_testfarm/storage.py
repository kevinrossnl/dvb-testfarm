# SPDX-License-Identifier: GPL-2.0-or-later
"""See what a safe test changed on the storage of a receiver, wherever it is.

A safe test promises to change nothing, so nothing is copied and nothing is put back. But
`dut.run` runs whatever the test asks. So before and after such a test we list every file
on the storage of the image: size, times, rights and owner, never the content. The system
notes the time of the last change itself, and a program cannot set that back.

Nothing is written on the receiver for this.
"""

import re
from fnmatch import fnmatchcase

from .state import EACH, match
from .undo import IGNORED, LONGEST, NETWORK, ON_IMAGE, by_itself

# Of a folder not the time: that changes with the names in it, and those are listed too.
# An image without `stat` has an `ls` that shows the same, some with seconds and some without.
LIST = (
    EACH
    + """\
cd / || exit 1
"""
    + ON_IMAGE
    + """\
if stat -c %a . >/dev/null 2>&1; then
  look() { each stat -c "$1 %a-%u-%g %s-%Y-%Z %n"; }
else
  long=-ldnc
  for more in --full-time -e; do
    ls -ldnc $more . >/dev/null 2>&1 && long="-ldnc $more" && break
  done
  look() { each ls $long | sed "s/^/$1 ls /"; }
fi
find . -xdev \\( "$@" \\) -prune -o ! -type d -print 2>/dev/null | look file 2>/dev/null
find . -xdev \\( "$@" \\) -prune -o -type d -print 2>/dev/null | look folder 2>/dev/null
true
"""
)
LS = re.compile(r"(\S+) +\d+ +(\d+) +(\d+) +(.*?) (\./.*)")


def record(ssh):
    """Return {path: (rights and owner, size and times)}; empty when it cannot tell."""
    found = {}
    script = LIST.replace("@NETWORK@", "|".join(NETWORK))
    for line in ssh.ask(script, timeout=180).splitlines():
        kind, _, rest = line.partition(" ")
        if rest.startswith("ls "):
            shown = LS.fullmatch(rest[3:])
            if not shown:
                continue
            mode, user, group, size, path = shown.groups()
            rights = f"{mode}-{user}-{group}"
            if mode.startswith("l"):
                path, _, target = path.partition(" -> ")
                size += target
        else:
            rights, _, rest = rest.partition(" ")
            size, _, path = rest.partition(" ")
        if kind in ("file", "folder") and path.startswith("./"):
            found[path[1:]] = (rights, size if kind == "file" else "")
    return found


def changes(before, after, system, compared=(), expected=(), ours=()):
    """Return what changed between two records, as texts for a person.

    compared  the files of which the content is compared as well: there only other rights
              are news, for a program may write the same again
    expected  what this receiver changes by itself: (pattern, reason)
    ours      what a round itself writes
    """
    if not before or not after:
        return [
            "this receiver cannot tell which other files changed: `stat`, `ls` or `find` misses"
            " something there"
        ]

    def expect(path):
        return (
            path in ours
            or IGNORED.search(path)
            or any(fnmatchcase(path, one) for one in system.crash_logs)
            or by_itself(path, system.by_itself)
            or any(match(f"file:{path}", one) for one, _ in expected)
        )

    texts = []
    for path in sorted(before.keys() | after.keys()):
        old, new = before.get(path), after.get(path)
        if old == new or expect(path):
            continue
        if old and new and old[0] == new[0] and path in compared:
            continue
        what = "new" if old is None else "gone" if new is None else "changed"
        texts.append(f"{path} ({what})")
    if not texts:
        return []
    more = f" and {len(texts) - LONGEST} more" if len(texts) > LONGEST else ""
    return [f"changed during a safe test, and not put back: {', '.join(texts[:LONGEST])}{more}"]
