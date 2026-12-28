# SPDX-License-Identifier: GPL-2.0-or-later
"""More that a test can do with a screen: whole lists, windows without keys, and typing."""

import contextlib
import time
from dataclasses import dataclass
from importlib.resources import files as package_files

from ..report import evidence
from ..wait import wait_until

QUIET = 3  # seconds; the list of channels opens right after the picture
MAIN_LIMIT = 60


@dataclass(frozen=True)
class Line:
    """One line of a list."""

    texts: tuple
    help: str = ""

    @property
    def text(self):
        return self.texts[0] if self.texts else ""

    @property
    def value(self):
        """The value of a setting, or None."""
        return self.texts[1] if len(self.texts) > 1 else None


def source():
    return package_files(__package__).joinpath("inside_more.py").read_text("utf-8")


class MoreScreens:
    """What `Screens` can do besides opening screens."""

    def windows(self):
        """Return what the windows say that show and get no keys, such as a message in a corner."""
        return [self.view(found) for found in self._ask("windows")["windows"]]

    def window(self, name, timeout=10):
        """Wait until this window shows, and return what it says.

        name   the name of a description, or of the class in enigma2
        """
        description = self._descriptions.get(name) if isinstance(name, str) else name
        classes = description.classes if description else (name,)
        seen = []

        def there():
            seen[:] = self.windows()
            return next((window for window in seen if window.name in classes), None)

        try:
            return wait_until(there, timeout, f"the window {' or '.join(classes)}")
        except TimeoutError:
            shown = ", ".join(window.name for window in seen) or "none"
            raise self.wrong(
                f"expected the window {' or '.join(classes)} within {timeout:g} s;"
                f" windows without keys that show: {shown}"
            ) from None

    def _shows(self, name):
        description = self._find(name)
        wanted = {"classes": description.classes, "when": description.when}
        return self._ask("look", wanted=wanted)["fits"]

    def main(self, quiet=QUIET, timeout=MAIN_LIMIT):
        """Wait until the picture is open and stays open, and return that screen.

        Without channels, enigma2 opens their list by itself after its start, and the main
        menu when that one closes. Both are closed.
        """
        began = time.monotonic()
        since = None
        while True:
            screen = self.current(timeout)
            now = time.monotonic()
            if screen.name in self._find("picture").classes:
                since = now if since is None else since
                if now - since >= quiet and screen.is_open():
                    return screen
            else:
                since = None
                if any(self._shows(name) for name in ("channels", "main menu")):
                    with contextlib.suppress(self.wrong):  # it may just have closed
                        screen.close()
            if now - began > timeout:
                raise self.wrong(
                    f"the picture did not stay open within {timeout:g} s; {screen.expected} is open"
                )
            time.sleep(min(0.25, quiet))


class MoreScreen:
    """What `Screen` can do besides pressing and reading."""

    def lines(self):
        """Return every line of the list, also those that you have to scroll to."""
        found = self._act("lines", "read the list")["lines"]
        if found is None:
            raise ValueError(f"{self.expected} has a list that does not give its lines")
        return [Line(tuple(texts), help) for texts, help in found]

    def type(self, text):
        """Type a text or a number, as on a keyboard, where the cursor is."""
        if not isinstance(text, str) or not text:
            raise ValueError("give at least one letter or digit, as text")
        taken = self._act("type_text", f"type {text!r}", text=text)["taken"]
        if taken < len(text):
            raise ValueError(
                f"{self.expected} did not take {text[taken]!r}, letter {taken + 1} of {text!r}"
            )
        evidence.step(f"type {text!r}")
        return self

    def _press_at_once(self, keys, long):
        """Press what goes in one step. Return the keys that are left."""
        names = [f"KEY_{key.upper()}" for key in keys]
        done = self._act("press_all", f"press {names[0][4:]}", keys=names, long=long)["pressed"]
        for key in keys[:done]:
            evidence.step(f"{'hold' if long else 'press'} {key.upper()}")
        return keys[done:]
