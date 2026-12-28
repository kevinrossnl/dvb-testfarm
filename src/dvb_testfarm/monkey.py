# SPDX-License-Identifier: GPL-2.0-or-later
"""Press random keys for hours, and watch for crashes and memory. See docs/endurance.md.

A key depends only on the seed and on its number. So a round can go on after an
interruption, and somebody else can press the same keys again.
"""

import json
import os
import random
import time
from bisect import bisect_right
from collections import Counter, deque
from dataclasses import dataclass, field
from importlib.resources import files as package_files
from itertools import accumulate
from pathlib import Path

from .crash import Enigma2Crash
from .report import evidence
from .screens import WrongScreen

FORMAT = 1  # of the journal
MEGABYTE = 1024  # in kB

# How often each key comes. Not here: power, because then the round is over;
# volume and mute, because somebody may sit next to the receiver; record.
KEYS = {
    "down": 14,
    "ok": 14,
    "right": 8,
    "exit": 7,
    "up": 6,
    "left": 5,
    "menu": 5,
    **dict.fromkeys(("red", "green", "yellow", "blue", "info"), 3),
    **dict.fromkeys(("channelup", "channeldown"), 2),
    **dict.fromkeys("0123456789", 1),
    **dict.fromkeys(("help", "text", "audio", "subtitle", "epg", "video", "tv", "radio"), 1),
    **dict.fromkeys(("play", "pause", "stop", "next", "previous"), 1),
}
LONG = 0.05  # this part of the keys is held down
NAMES, ENDS = tuple(KEYS), tuple(accumulate(KEYS.values()))

# What a round stays away from: it erases, writes the flash, installs, or ends
# enigma2. It is compared with the names in the code of enigma2, and with texts.
AVOID = "|".join(
    (
        "factory|(?<![a-z])reset|wipe|erase|delete|remove|purge",
        "flash|multi.?boot|kexec|chkroot|sdswap|frontprocessor|fsbl|recovery",
        "(?<!in)format(?![a-z])|mkfs|fdisk|partition|hard.?disk|device.?manager",
        "backup|restore|software|upgrade|update|opkg|ipkg|package|install",
        "reboot|restart|shut.?down|stand.?by|quit(?!e)|power.?off",
        "script.?runner|screens.console|file.?commander|wizard|button.?setup|hot.?key",
    )
)
MOVES = {"up", "down", "left", "right"}
DIRECT = {*"0123456789", "red", "green", "yellow", "blue"}  # may choose a line at once

EVERY = 30  # seconds between two looks at the memory
TELL = 300  # seconds between two lines for the user
TRIES = 5  # the screen changed just before the key
STUCK = 20  # times EXIT, and still on a screen to stay away from
LAST = 20  # keys to show after a crash


class Stuck(Exception):
    """The round cannot leave a screen that it must stay away from."""


def key(seed, number):
    """Return the key with this number, and whether it is held down.

    Only `random()` itself is promised to stay the same in every Python.
    """
    chance = random.Random(f"{seed}/{number}")
    left = chance.random() * ENDS[-1]
    long = chance.random() < LONG
    position = bisect_right(ENDS, left)
    return NAMES[min(position, len(NAMES) - 1)], long


def refusal(name, seen):
    """Return why this key must not be pressed now, or "" if it may."""
    if name == "exit":
        return ""
    if seen["screen"]:
        return f"this screen: {seen['screen']}"
    if name in MOVES:
        return ""
    if seen["question"]:
        return "a question; the answer could be yes"
    if seen["chosen"]:
        return f"the chosen line: {seen['chosen']}"
    if seen["lines"] and name in DIRECT:
        return f"a line in this list: {seen['lines']}"
    return ""


@dataclass
class Round:
    """What happened in one round, also before an interruption."""

    seed: object
    seconds: float = 0
    pressed: int = 0
    skipped: int = 0
    number: int = 0  # of the last key
    first: int = 1  # the first key on this device, so with its settings as new
    restarts: int = 0  # after a known crash that ended enigma2
    screens: Counter = field(default_factory=Counter)
    avoided: Counter = field(default_factory=Counter)
    known: Counter = field(default_factory=Counter)  # crashes that did not end the round
    usage: list = field(default_factory=list)  # samples, the oldest first
    last: deque = field(default_factory=lambda: deque(maxlen=LAST))
    end: str = ""

    def take(self, line):
        """Add one line of the journal."""
        self.seconds = max(self.seconds, line.get("at", 0))
        if "start" in line:
            self.first = line["start"]
        elif "restart" in line:
            self.restarts += 1
        elif "memory" in line:
            self.usage.append(line)
        elif "key" in line:
            self.number = line["key"]
            if "why" in line:
                self.skipped += 1
                self.avoided[line["why"]] += 1
            else:
                self.pressed += 1
                self.screens[line["screen"]] += 1
                self.last.append(line)
        elif "known" in line:
            self.known[line["known"]] += 1
        elif "end" in line:
            self.end = line["end"]

    @property
    def growth(self):
        """MB per hour in the second half, of the process that ran longest.

        In the first half enigma2 opens every screen for the first time, and that
        costs memory once. None if there are too few samples to say anything.
        """
        by_process = {}
        for sample in self.usage:
            by_process.setdefault((sample["from"], sample["process"]), []).append(sample)
        longest = max(by_process.values(), key=len, default=[])
        half = longest[len(longest) // 2 :]
        if len(half) < 5:
            return None
        times = [sample["at"] / 3600 for sample in half]
        sizes = [sample["memory"] / MEGABYTE for sample in half]
        middle, average = sum(times) / len(times), sum(sizes) / len(sizes)
        spread = sum((moment - middle) ** 2 for moment in times)
        if not spread:
            return None
        pairs = zip(times, sizes, strict=True)
        return sum((moment - middle) * (size - average) for moment, size in pairs) / spread

    def summary(self):
        lines = [
            f"seed {self.seed}: {self.pressed} keys pressed and {self.skipped} left out"
            f" in {self.seconds / 60:.0f} minutes, on {len(self.screens)} screens"
        ]
        if self.usage:
            sizes = [sample["memory"] / MEGABYTE for sample in self.usage]
            text = f"memory: {sizes[0]:.0f} MB at first, {sizes[-1]:.0f} MB at the end,"
            text += f" {max(sizes):.0f} MB at most"
            if self.growth is not None:
                text += f"; {self.growth:+.1f} MB per hour in the second half"
                if self.restarts:
                    text += " of the longest time without a restart"
            lines.append(text)
        lines += [f"known crash, {count} x: {text}" for text, count in self.known.most_common()]
        if self.restarts:
            lines.append(f"enigma2 was started again {self.restarts} x")
        return "\n".join(lines)

    def table(self):
        """Return the memory over time as text."""
        rows = ["minute  memory (MB)  processor (s)  open files  key"]
        for one in self.usage:
            rows.append(
                f"{one['at'] / 60:6.1f}  {one['memory'] / MEGABYTE:11.1f}"
                f"  {one['processor']:13.1f}  {one['files']:10}  {one['number']}"
            )
        return "\n".join(rows)

    def counts(self):
        """Return the screens, and what was avoided, the most frequent first."""
        lines = [f"{count:6}  {name}" for name, count in self.screens.most_common()]
        lines += ["", "left out:"]
        lines += [f"{count:6}  {why}" for why, count in self.avoided.most_common()]
        return "\n".join(lines)


class Monkey:
    """Presses random keys. `screens` is the fixture of that name.

    `known` holds parts of the text of crashes that must not end the round, such
    as "Screens/Timers.py:213". An empty text fits every crash.
    """

    def __init__(self, screens, seed, journal=None, avoid=AVOID, known=()):
        self.screens = screens
        self.seed = seed
        self.journal = Path(journal) if journal else None
        self.avoid = avoid
        self.known = [known] if isinstance(known, str) else list(known)
        self._source = package_files(__package__).joinpath("monkey_inside.py").read_text("utf-8")
        self._file = None

    # Asking enigma2

    def _ask(self, call):
        return self.screens.dut.python(f"{self._source}\nresult = {call}\n")

    # The journal: one line of JSON for everything that happens

    def _header(self):
        versions = self.screens.dut.versions()
        return {"format": FORMAT, "seed": self.seed, "avoid": self.avoid, "versions": versions}

    def _write(self, **line):
        self.round.take(line)
        if self._file:
            self._file.write(json.dumps(line) + "\n")
            self._file.flush()  # enough when this process is killed
            if "key" not in line:
                os.fsync(self._file.fileno())  # and this after a power cut

    def _open(self, first):
        """Go on with the round in the journal, or begin a new one."""
        self.round = Round(self.seed, number=first - 1)
        header = self._header()
        lines, size = read_journal(self.journal) if self.journal else ([], 0)
        if lines:
            old = Round(self.seed)
            for line in lines[1:]:
                old.take(line)
            if lines[0] == json.loads(json.dumps(header)) and not old.end and first == 1:
                self.round = old
                self._file = self.journal.open("r+")
                self._file.truncate(size)  # half a line, after a power cut
                self._file.seek(size)
                self.screens.dut.say(
                    f"going on after key {old.number}, {old.seconds / 60:.0f} minutes done"
                )
                return
            self.journal.replace(f"{self.journal}.previous")
        if self.journal:
            self.journal.parent.mkdir(parents=True, exist_ok=True)
            self._file = self.journal.open("w")
            self._file.write(json.dumps(header) + "\n")

    # The round

    def run(self, minutes=None, keys=None, first=1):
        """Press keys for this long, or until this many, and return the `Round`.

        With a journal it goes on where an interrupted round was; the minutes and
        the keys of before count. A crash, or an enigma2 that no longer answers,
        ends the round with that exception, and a note that says how to repeat it.
        """
        if (minutes is None) == (keys is None):
            raise ValueError("say either how many minutes or how many keys")
        dut = self.screens.dut
        if dut.receiver:
            # Settings of the network or the picture can put a receiver out of reach.
            raise ValueError("random keys are not for a receiver yet")
        self.screens.wait_until_started()
        self._open(first)
        stop_after = None if keys is None else first + keys - 1
        try:
            self._press_keys(None if minutes is None else minutes * 60, stop_after)
            self._write(end="done", at=self.round.seconds)
        except Exception as error:  # not Ctrl-C or a lost device: then it can go on
            what = "crash" if isinstance(error, Enigma2Crash) else type(error).__name__
            self._write(end=what, at=self.round.seconds, error=str(error))
            error.add_note(self._how_to_repeat())
            raise
        finally:
            if self._file:
                self._file.close()
                self._file = None
            self._hand_over()
        return self.round

    def _press_keys(self, seconds, stop_after):
        before = self.round.seconds
        began = time.monotonic()

        def at():
            return round(before + time.monotonic() - began, 2)

        self._write(start=self.round.number + 1, at=at())
        self._told = self._measured = None
        while True:
            try:
                self._press_until_crash(at, seconds, stop_after)
                self._look()  # the last key may have crashed enigma2
                break
            except Enigma2Crash as error:
                if not any(text in str(error) for text in self.known):
                    raise
                crash = f"{error.crash.error} at {error.crash.where or 'an unknown place'}"
                self._write(known=crash, number=self.round.number, at=at(), details=str(error))
                self._recover(at)
        self._measure(at())

    def _recover(self, at):
        """Wait until enigma2 goes on after a known crash; start it if it ended."""
        try:
            self.screens.wait_until_started()
        except Exception:
            self.screens.dut.stop_enigma2()
            self.screens.dut.start_enigma2()
            self.screens.wait_until_started()
            self._write(restart=self.round.number + 1, at=at())

    def _press_until_crash(self, at, seconds, stop_after):
        seen, exits = None, 0
        while True:
            now = at()
            if self._measured is None or now - self._measured >= EVERY:
                self._measure(now)
                self._measured = now
            if seconds is not None and now >= seconds:
                return
            number = self.round.number + 1
            if stop_after is not None and number > stop_after:
                return
            name, long = key(self.seed, number)
            # After a key that was left out, the screen is the same.
            if seen is None:
                screen, seen = self._look()
            if why := refusal(name, seen):
                self._write(key=number, left_out=name, why=why, at=now)
                continue
            if not (seen["screen"] or seen["question"]):
                exits = 0
            elif name == "exit":
                exits += 1
            if exits > STUCK:
                raise Stuck(f"{seen['name']} stays open after {STUCK} times EXIT")
            self._press(number, name, long, screen, seen, at)
            seen = None

    def _press(self, number, name, long, screen, seen, at):
        """Press the key; look again if another screen opened just before it."""
        pressed = {"key": number, "press": name, "long": long}
        for _ in range(TRIES):
            where = f"{seen['name']} {seen['menu']}".strip()
            try:
                screen.press(name, long=long)
            except WrongScreen:
                screen, seen = self._look()
                if why := refusal(name, seen):
                    self._write(key=number, left_out=name, why=why, at=at())
                    return
            except Exception:  # the key did arrive, and enigma2 crashed at once
                self._write(**pressed, screen=where, at=at())
                raise
            else:
                self._write(**pressed, screen=where, at=at())
                return
        self._write(key=number, left_out=name, why="the screen kept changing", at=at())

    def _look(self):
        screen = self.screens.current()
        return screen, self._ask(f"peek(session, {self.avoid!r})")

    def _measure(self, now):
        used = self._ask("usage()")
        self._write(**used, number=self.round.number, at=now, **{"from": self.round.first})
        if self._told is None or now - self._told >= TELL:
            self._told = now
            self.screens.dut.say(
                f"minute {now / 60:.0f}, key {self.round.number}:"
                f" {used['memory'] / MEGABYTE:.0f} MB, {len(self.round.screens)} screens"
            )

    # Afterwards

    def _how_to_repeat(self):
        done, options = self.round, "" if self.avoid == AVOID else ", avoid=..."
        options += ", known=..." if done.known else ""
        count = done.number - done.first + 1
        lines = [
            f"{len(done.last)} last keys before this:",
            *(f"  {one['key']}: {told(one)} on {one['screen']}" for one in done.last),
            "to press the same keys again, on a new device, such as a new container:",
            f"  Monkey(screens, seed={self.seed!r}{options}).run(first={done.first}, keys={count})",
        ]
        return "\n".join(lines)

    def _hand_over(self):
        evidence.log("random keys", self.round.summary())
        evidence.log("random keys: memory over time", self.round.table())
        evidence.log("random keys: screens", self.round.counts())


def told(line):
    return f"{'hold' if line['long'] else 'press'} {line['press'].upper()}"


def read_journal(path):
    """Return the complete lines of a journal, and how many bytes they take."""
    lines, size = [], 0
    if path.exists():
        for line in path.read_bytes().splitlines(keepends=True):
            try:
                if not line.endswith(b"\n"):
                    break
                lines.append(json.loads(line))
            except ValueError:
                break
            size += len(line)
    if lines and not (isinstance(lines[0], dict) and "format" in lines[0]):
        raise ValueError(f"{path} is not the journal of a round")
    return lines, size
