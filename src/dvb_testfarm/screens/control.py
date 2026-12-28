# SPDX-License-Identifier: GPL-2.0-or-later
"""What a test uses: `Screens` for enigma2 as a whole, `Screen` for one open screen."""

import contextlib
import json
import re
from dataclasses import dataclass
from importlib.resources import files as package_files

from ..crash import LOG_NAMES
from ..report import evidence
from ..wait import wait_until
from . import more
from .descriptions import DESCRIPTIONS, Description

SKINS = "/usr/share/enigma2"
SETTINGS = "/etc/enigma2/settings"
KEY = re.compile(r"[a-z0-9_]+")
OPEN_LIMIT = 10
START_LIMIT = 60
SETTLE_LIMIT = 5  # one screen closes and the next one takes over
# Somebody may be left without sound, and not know why.
REFUSED_ON_RECEIVER = {"mute"}


class WrongScreen(Exception):
    """The expected screen is not open, so nothing was pressed or read."""


@dataclass(frozen=True)
class View:
    """What a screen says at one moment."""

    name: str
    title: str
    texts: dict
    row: int | None
    rows: int
    line: tuple
    cut_off: list

    @property
    def selected(self):
        return self.line[0] if self.line else None


def told(found):
    """Describe the open screen for a message."""
    if not found:
        return "no screen is open"
    text = f"{found['name']} {found['title']!r} is open"
    return f"{text}: {json.dumps(found['says'], ensure_ascii=False)}" if found["says"] else text


class Screens(more.MoreScreens):
    """The screens of the enigma2 of one test."""

    def __init__(self, dut, watch, files):
        self.dut = dut
        self.watch = watch  # looks for crashes
        self.files = files  # puts files back after the test
        inside = package_files(__package__).joinpath("inside.py").read_text("utf-8")
        self._source = inside + more.source()
        self._descriptions = dict(DESCRIPTIONS)
        self.restarted = False

    wrong = WrongScreen

    @staticmethod
    def view(found):
        return View(**{**found, "line": tuple(found["line"])})

    # Talking to enigma2

    def _ask(self, question, timeout=60, **arguments):
        """Call a function of inside.py. A crash comes out as Enigma2Crash."""
        folders = [[folder, LOG_NAMES] for folder in self.watch.folders]
        words = json.dumps({"crash_folders": folders, **arguments})
        call = f"\nimport json\nresult = {question}(session, **json.loads({words!r}))\n"
        try:
            found = self.dut.python(self._source + call, timeout=timeout)
        except Exception:
            self.watch.look()  # if enigma2 crashed, that is the reason
            raise
        self.watch.look(found["crash_logs"])
        return found

    # Screens

    def describe(self, description):
        """Add a description, or replace the one with this name."""
        self._descriptions[description.name] = description

    def _find(self, name):
        if isinstance(name, Description):
            return name
        if name not in self._descriptions:
            known = ", ".join(sorted(self._descriptions))
            raise ValueError(f"no description of a screen {name!r}; known: {known}")
        return self._descriptions[name]

    def open(self, name, timeout=OPEN_LIMIT, **arguments):
        """Open a screen by the name of its description, and return it."""
        description = self._find(name)
        if not description.opens:
            raise ValueError(f"the description of {description} does not say how to open it")
        evidence.step(f"open the screen {description.name}")

        def start():
            source = description.opens
            return self._ask("start", source=source, arguments=arguments)["done"]

        wait_until(start, timeout, "enigma2 to be ready for another screen")
        return self.wait_for(description, timeout)

    def wait_for(self, name, timeout=OPEN_LIMIT):
        """Wait until this screen is open, and return it."""
        description = self._find(name)
        wanted = {"classes": description.classes, "when": description.when}
        last = {}

        def there():
            last.update(self._ask("look", wanted=wanted))
            return last["fits"]

        try:
            wait_until(there, timeout, str(description))
        except TimeoutError:
            raise WrongScreen(
                f"expected {description} within {timeout:g} s, but {told(last.get('open'))}"
            ) from None
        return Screen(self, last["open"], str(description))

    def current(self, timeout=SETTLE_LIMIT):
        """Return the screen that is open now."""
        last = {}

        def there():
            last.update(self._ask("look"))
            return last["ready"] and last["open"]

        wait_until(there, timeout, "a screen that listens to keys")
        found = last["open"]
        return Screen(self, found, f"{found['name']} {found['title']!r}")

    def picture(self, name=None):
        """Return the whole display as a PNG. With a name it is also in the report."""
        data = self.dut.picture()
        if name is not None:
            evidence.picture(name, data)
        return data

    # Skins, languages and other settings

    def skins(self):
        return self._ask("available", skins_folder=SKINS)["skins"]

    def languages(self):
        return self._ask("available", skins_folder=SKINS)["languages"]

    @contextlib.contextmanager
    def stopped(self):
        """Stop enigma2, for a test that prepares files, and start it again after that."""
        self.files.check_allowed()
        evidence.step("stop enigma2")
        self.restarted = True
        self.dut.stop_enigma2()
        yield
        evidence.step("start enigma2")
        self.dut.start_enigma2()
        self.wait_until_started()

    def wait_until_started(self, timeout=START_LIMIT):
        """Wait until enigma2 has started and shows a screen."""
        wait_until(lambda: self._ask("look", timeout=timeout)["ready"], timeout, "enigma2 to start")

    def use(self, skin=None, language=None, settings=None):
        """Start enigma2 again with this skin, this language and these settings."""
        wanted = dict(settings or {})
        if skin is not None:
            wanted["config.skin.primary_skin"] = skin
        if language is not None:
            code, _, country = language.partition("_")
            wanted["config.misc.locale"] = language
            wanted["config.misc.language"] = code
            wanted["config.misc.country"] = country
        with self.stopped():
            self.files.settings(SETTINGS, wanted)
        # enigma2 falls back to another skin or language without an error.
        found = self._ask("in_use")
        for what, value in (("skin", skin), ("language", language)):
            if value is not None and found[what] != value:
                raise ValueError(f"enigma2 did not take the {what} {value}; it uses {found[what]}")


class Screen(more.MoreScreen):
    """One open screen. Once it is closed it stays closed, whatever opens later."""

    def __init__(self, screens, found, expected):
        self._screens = screens
        self._wanted = {"mark": found["mark"]}
        self.name = found["name"]
        self.expected = expected

    def __repr__(self):
        return f"<Screen {self.expected}>"

    def _act(self, question, what, **arguments):
        """Do something with this screen, or say which other screen is open."""
        found = {}

        def done():
            found.clear()
            found.update(self._screens._ask(question, wanted=self._wanted, **arguments))
            # Another screen that listens to keys does not go away by waiting.
            return "unknown" in found or found["done"] or found["ready"]

        with contextlib.suppress(TimeoutError):
            wait_until(done, SETTLE_LIMIT, what)
        if "unknown" in found:
            raise ValueError(f"cannot {what}: enigma2 has no such key")
        if not found["done"]:
            raise WrongScreen(f"cannot {what}: expected {self.expected}, but {told(found['open'])}")
        return found

    def press(self, *keys, long=False, opens=None, timeout=OPEN_LIMIT, at_once=False):
        """Press keys, one by one, each only if this screen is open.

        Return the screen that `opens` names, once it is open. Without it: this one.
        With `at_once` enigma2 gets them all in one step: faster, but it does nothing
        else between two keys, such as drawing.
        """
        if not keys:
            raise ValueError("name at least one key")
        for key in keys:
            if not isinstance(key, str) or not KEY.fullmatch(key):
                raise ValueError(f"not the name of a key: {key!r}")
            if key in REFUSED_ON_RECEIVER and self._screens.dut.receiver:
                raise ValueError(f"the key {key.upper()} is never sent to a receiver")
        while at_once and keys:  # more than once if the screen was away for a moment
            keys = self._press_at_once(keys, long)
        for key in keys:
            what = f"{'hold' if long else 'press'} {key.upper()}"
            self._act("press", what, key=f"KEY_{key.upper()}", long=long)
            evidence.step(what)
        return self._screens.wait_for(opens, timeout) if opens else self

    def read(self):
        """Return what this screen says now."""
        return self._screens.view(self._act("read", "read")["view"])

    def is_open(self):
        """Tell whether this screen is the one that gets the keys."""
        return self._screens._ask("look", wanted=self._wanted)["fits"]

    def picture(self, name=None):
        """Return a PNG of the display while this screen is open."""
        self._act("read", "take a picture")
        return self._screens.picture(name)

    def close(self, timeout=OPEN_LIMIT):
        """Press EXIT and wait until another screen gets the keys."""
        self.press("exit")
        last = {}

        def gone():
            last.update(self._screens._ask("look", wanted=self._wanted))
            return last["ready"] and not last["fits"]

        try:
            wait_until(gone, timeout, f"{self.expected} to close")
        except TimeoutError:
            raise WrongScreen(f"{self.expected} is still open after EXIT") from None
