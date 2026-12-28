# SPDX-License-Identifier: GPL-2.0-or-later
"""Recognise a crash of enigma2, from the log it writes or from its last words.

enigma2 writes a file for every crash, with the traceback or the signal between
hundreds of other lines. The name and the folder differ from image to image.
"""

import re
import shlex
from dataclasses import dataclass

LOG_NAMES = "*nigma2*rash*.log"
START = "Traceback (most recent call last):"
# enigma2 can write the seconds since the start, the time of day, or both.
STAMP = re.compile(r"^(?:(?:\{\d+\})?<? *\d+\.\d+> ?)?(?:\d\d:\d\d:\d\d\.\d+ ?)?")
FRAME = re.compile(r' +File "(?P<file>[^"]+)", line (?P<line>\d+)(?:, in (?P<function>.+))?')
ERROR = re.compile(r"[A-Za-z_][\w.]*(: .*)?$")
SIGNAL = re.compile(r"FATAL SIGNAL")
BACKTRACE = "Backtrace:"
PYTHON_FOLDER = "/enigma2/python/"


@dataclass(frozen=True)
class Crash:
    """One crash of enigma2."""

    log: str  # the path of the crash log, or "" when there is none
    error: str  # such as "KeyError: 'menu'"
    where: str  # the last place in its code, such as "Screens/Menu.py:571 in keyOk"
    details: str  # the traceback

    def __str__(self):
        text = f"enigma2 crashed: {self.error}"
        if self.where:
            text += f"\nat {self.where}"
        if self.log:
            text += f"\ncrash log: {self.log}"
        return f"{text}\n{self.details}".rstrip()


class Enigma2Crash(Exception):
    """enigma2 crashed during the test. `crash` tells how."""

    def __init__(self, crash):
        super().__init__(str(crash))
        self.crash = crash


def tracebacks(lines):
    """Return every traceback as (first line, lines), without what is around it."""
    found = []
    for number, line in enumerate(lines):
        if not line.startswith(START):
            continue
        block = [line]
        for following in lines[number + 1 :]:
            block.append(following)
            if not following.startswith(" "):  # the error itself ends it
                break
        if ERROR.match(block[-1]) and len(block) > 1:
            found.append((number, block))
    return found


def parse(text, log=""):
    """Return the crash that a crash log, or another log, ends with. None if there is none.

    A traceback that enigma2 caught and printed long before is not the reason, but
    the last one before the end is. After a signal there is no traceback.
    """
    lines = [STAMP.sub("", line) for line in text.splitlines()]
    fatal = [number for number, line in enumerate(lines) if SIGNAL.search(line)]
    if fatal:
        start = max((n for n in range(fatal[-1]) if BACKTRACE in lines[n]), default=fatal[-1])
        details = [line.strip() for line in lines[start : fatal[-1] + 1]]
        return Crash(log, "a fatal signal, not an error in Python", "", "\n".join(details))
    found = tracebacks(lines)
    if not found:
        return None
    _, block = found[-1]
    frames = [match for line in block if (match := FRAME.match(line))]
    where = ""
    if frames:
        # An error in a module of Python itself: name the line of enigma2 that called it.
        own = [frame for frame in frames if PYTHON_FOLDER in frame["file"]]
        last = (own or frames)[-1]
        where = f"{last['file'].rpartition(PYTHON_FOLDER)[2]}:{last['line']}"
        if last["function"]:
            where += f" in {last['function']}"
    return Crash(log, block[-1], where, "\n".join(block))


def logs(place, folders):
    """Return the paths of the crash logs on the device, the oldest first."""
    patterns = " ".join(f"{shlex.quote(folder)}/{LOG_NAMES}" for folder in folders)
    # `ls` complains about a pattern without a file; that is no problem.
    done = place.run(["sh", "-c", f"ls -1tr {patterns} 2>/dev/null"])
    return done.stdout.splitlines()


def read(place, path):
    """Return the crash that this crash log is about."""
    text = place.read(path).decode(errors="replace")
    return parse(text, path) or Crash(path, "an unknown reason", "", "")


class Watch:
    """Looks for crashes during one test. Every crash is told once."""

    def __init__(self, place):
        self.place = place
        self.folders = tuple(getattr(place, "crash_folders", ()))
        self.known = set()
        if place.receiver and self.folders:
            # Any other place is new for every test: what is there belongs to it.
            self.known.update(logs(place, self.folders))

    def look(self, paths=None):
        """Raise Enigma2Crash if there is a new crash log."""
        if paths is None:
            paths = logs(self.place, self.folders) if self.folders else []
        new = [path for path in paths if path not in self.known]
        self.known.update(new)
        if new:
            # The first one: what follows is often a consequence.
            raise Enigma2Crash(read(self.place, new[0]))
