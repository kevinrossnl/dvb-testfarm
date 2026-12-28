# SPDX-License-Identifier: GPL-2.0-or-later
"""Rounds on this computer: one test on one receiver, from lock to release.

A round is on disk before anything happens on the receiver, and its state
before the test before the test starts. When this computer stops halfway, the
next round finds the file and finishes the work.

While a round runs, its process holds a lock on a second file. The operating
system lets go of that lock when the process ends, however it ends.
"""

import json
import os
import time

from .backup import private_folder

try:
    import fcntl
except ImportError:  # Windows
    import msvcrt

    def lock_file(file):
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)

else:

    def lock_file(file):
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


class Round:
    """A round that this process is busy with."""

    def __init__(self, folder, id, test, before=None, alive=None):
        folder = private_folder(folder)
        self.id = id
        self.test = test
        self.before = before
        self._path = folder / f"{id}.json"
        self._alive_path = folder / f"{id}.alive"
        self._alive = alive
        if alive is None:
            self._alive = self._alive_path.open("w")
            lock_file(self._alive)
            self.save(before)

    def save(self, before):
        """Write it down, so that it is still there after a power cut."""
        self.before = before
        text = json.dumps({"test": self.test, "started": int(time.time()), "before": before})
        new = self._path.with_suffix(".new")
        handle = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(handle, "w") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        new.replace(self._path)

    def leave(self):
        """Stop, but let a next round finish it."""
        self._alive.close()

    def end(self):
        """Everything is done: forget the round."""
        self._path.unlink(missing_ok=True)
        self._alive.close()
        self._alive_path.unlink(missing_ok=True)


def unfinished(folder):
    """Return the rounds that nobody is busy with. They are now of this process."""
    found = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        alive = path.with_suffix(".alive").open("a")
        try:
            lock_file(alive)
        except OSError:  # it is running
            alive.close()
            continue
        try:
            data = json.loads(path.read_text())
        except FileNotFoundError:  # it ended just now
            alive.close()
            path.with_suffix(".alive").unlink(missing_ok=True)
            continue
        except ValueError:
            data = {}
        test = data.get("test", "an unknown test")
        found.append(Round(folder, path.stem, test, data.get("before"), alive))
    return found
