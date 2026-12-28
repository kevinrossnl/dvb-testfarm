# SPDX-License-Identifier: GPL-2.0-or-later
"""Repeat one test everywhere: open every screen of enigma2 and press every key there.

docs/findings.md explains it. This finds candidates. A candidate is no finding yet:
errors are caught and screens are taken away here, so press the same keys again in
an enigma2 that has just started.
"""

import contextlib
import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from importlib.resources import files as package_files

from .. import crash
from ..places.pc import Enigma2Error

PYTHON = "/usr/lib/enigma2/python"
WORK = "/tmp/dvb-testfarm-sweep"
QUIET = 60  # seconds without a key: enigma2 hangs
STOPS = 4  # times that enigma2 may stop at one screen, before the next one follows
LOOK = 2  # seconds between two looks

# Not power, because that ends the round; not volume and mute, which never reach a screen.
KEYS = (
    *("ok", "exit", "menu", "info", "epg", "up", "down", "left", "right"),
    *("red", "green", "yellow", "blue", "channelup", "channeldown", *"0123456789"),
    *("next", "previous", "play", "pause", "playpause", "stop", "rewind", "fastforward"),
    *("tv", "radio", "text", "help", "audio", "subtitle", "video", "back", "delete", "home", "end"),
    *("record", "pvr", "list", "bookmarks", "favorites", "search", "timer", "pageup", "pagedown"),
    *(f"long {key}" for key in ("ok", "exit", "menu", "info", "epg", "up", "down", "left")),
    *(f"long {key}" for key in ("right", "red", "green", "yellow", "blue", "stop", "0", "text")),
)
AVOID = r"FactoryReset|TryQuitMainloop|QuitMainloop|Standby|^Screen$|Summary$"


@dataclass
class Error:
    """One place in the code of enigma2 that raised an error."""

    crash: crash.Crash
    ways: list = field(default_factory=list)  # (path, row, key)

    @property
    def place(self):
        return self.crash.where, self.crash.error


@dataclass
class Result:
    errors: dict = field(default_factory=dict)  # by place
    opened: dict = field(default_factory=dict)  # path -> name of the screen
    pressed: int = 0
    ended: Counter = field(default_factory=Counter)  # what ended enigma2, and how often
    hung: list = field(default_factory=list)
    broken: list = field(default_factory=list)  # errors of the sweep itself
    given_up: list = field(default_factory=list)  # screens where enigma2 stopped too often
    unfinished: list = field(default_factory=list)  # what the time was too short for

    def add(self, found, way):
        error = self.errors.setdefault(
            (found.where, re.sub(r"0x\w+", "", found.error)), Error(found)
        )
        error.ways.append(way)

    def table(self):
        lines = [
            f"{len(self.opened)} screens, {self.pressed} keys, {len(self.errors)} errors,"
            f" {len(self.unfinished)} screens not done"
        ]
        for error in sorted(self.errors.values(), key=lambda error: -len(error.ways)):
            path, row, key = error.ways[0]
            lines += [
                f"{error.crash.error}",
                f"    at {error.crash.where}, {len(error.ways)} times",
                f"    first: {' > '.join(path)}, line {row}, key {key}",
            ]
        lines += [f"ended {count} times: {what}" for what, count in self.ended.items()]
        lines += [f"given up: {path}" for path in self.given_up]
        lines += [f"no answer after: {way}" for way in self.hung]
        return "\n".join(lines)


class Sweep:
    """Opens screens and presses keys in the enigma2 of one test."""

    def __init__(self, dut, keys=KEYS, avoid=AVOID, each=1, most=8, deep=2, late=0, after_start=""):
        if dut.receiver:
            raise ValueError("a sweep crashes enigma2 on purpose; never do that on a receiver")
        self.dut = dut
        self.after_start = after_start  # Python that must run in every new enigma2
        self.settings = {"keys": list(keys), "avoid": avoid, "each": each, "most": most}
        # With `late` it presses no keys: it leaves every screen before the programs that
        # the screen started have answered. They then take this many seconds more.
        self.settings |= {"deep": deep, "late": late}
        self.source = package_files(__package__).joinpath("sweep_inside.py").read_text("utf-8")
        self.watch = crash.Watch(dut)

    def _ask(self, call):
        return self.dut.python(f"{self.source}\nresult = {call}\n", timeout=120)

    def everything(self):
        """Return every way to open a screen, and the modules that do not load."""
        return self._ask(f"everything({PYTHON!r}, {self.settings['avoid']!r})")

    def run(self, ways, minutes=30):
        result = Result()
        state = {
            **self.settings,
            "todo": [[way] for way in ways],
            "position": 0,
            "pressed": 0,
            "taken": 0,
            "seen": [],
            "opened": {},
            "done": False,
            "at": [["the start"], None, ""],
        }
        self.dut.run(["mkdir", "-p", WORK])
        stops = Counter()  # how often enigma2 stopped at a screen
        end = time.monotonic() + 60 * minutes
        while not state["done"] and state["todo"] and time.monotonic() < end:
            self.dut.write(f"{WORK}/state", json.dumps(state).encode())
            self.dut.run(["rm", "-f", f"{WORK}/found"])
            with contextlib.suppress(Enigma2Error):  # it had ended already
                self._ask(f"begin(session, {WORK!r})")
            self._follow(result, end)
            state = json.loads(self.dut.read(f"{WORK}/state"))
            self._collect(result)
            if not state["done"] and state["todo"]:
                path = " > ".join(state["todo"][0])
                stops[path] += 1
                state["position"] += 1  # not the same key again
                if stops[path] >= STOPS:
                    result.given_up.append(path)
                    state["todo"].pop(0)
                    state["position"] = 0
                self.dut.stop_enigma2()
                self.dut.start_enigma2()
                self._prepare()
        result.opened, result.pressed = state["opened"], state["pressed"]
        result.unfinished = state["todo"]
        return result

    def _prepare(self):
        """Do in a new enigma2 what the test wants. The loop sees it when that crashes."""
        if self.after_start:
            with contextlib.suppress(Enigma2Error):
                self.dut.python(self.after_start)

    def _follow(self, result, end):
        """Wait until the sweep is ready, enigma2 is gone, or it hangs."""
        last, since = None, time.monotonic()
        while time.monotonic() < end:
            time.sleep(LOOK)
            text = self.dut.run(["cat", f"{WORK}/state"]).stdout
            for path in crash.logs(self.dut, self.watch.folders):
                if path not in self.watch.known:
                    self.watch.known.add(path)
                    result.add(crash.read(self.dut, path), json.loads(text)["at"])
                    since = time.monotonic()
            ended = self.dut.run(["cat", "/opt/dvb-testfarm/ended"]).stdout.strip()
            if ended:
                path, row, key = json.loads(text)["at"]
                result.ended[f"{' > '.join(path)}, line {row}, key {key}: code {ended}"] += 1
                return
            if json.loads(text)["done"]:
                return
            if text != last:
                last, since = text, time.monotonic()
            elif time.monotonic() - since > QUIET:
                result.hung.append(str(json.loads(text)["at"]))
                return

    def _collect(self, result):
        for line in self.dut.run(["cat", f"{WORK}/found"]).stdout.splitlines():
            found = json.loads(line)
            if "broken" in found:
                result.broken.append(found["broken"])
                continue
            last = found["error"].strip().splitlines()[-1]
            parsed = crash.parse(found["error"]) or crash.Crash("", last, "", found["error"])
            result.add(parsed, (found["path"], found["row"], found["key"]))
