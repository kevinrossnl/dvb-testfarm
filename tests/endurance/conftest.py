# SPDX-License-Identifier: GPL-2.0-or-later
"""A tiny enigma2 for the tests: real Python objects, but only a few screens."""

import functools
import types

import pytest

from dvb_testfarm.crash import Crash, Enigma2Crash
from dvb_testfarm.screens import WrongScreen


class Screen:
    """The base class of every screen in enigma2."""

    module = "Screens.Example"
    menuID = None
    entries = ()  # what a line opens: the name of a class below, or None

    def __init__(self):
        self.part = types.SimpleNamespace(
            list=[self.line(entry) for entry in self.entries], getCurrent=self.current
        )
        self.row = 0

    def line(self, entry):
        return (entry or "nothing",)

    def current(self):
        return self.part.list[self.row] if self.part.list else None

    def __contains__(self, name):  # a list of settings has the name "config"
        return name == "config" and isinstance(self, Setup)

    def values(self):
        return [self.part]


class InfoBarButtonSetup:
    """A part of the picture that is no screen."""


class InfoBar(InfoBarButtonSetup, Screen):
    pass


class Menu(Screen):
    menuID = "mainmenu"
    entries = ("Setup", "Plugins", "Question", "FactoryReset")


class Setup(Screen):
    entries = ("Reset", None, None)


class Plugins(Screen):
    entries = ("Setup", "Harmless")


class Harmless(Screen):
    pass


class FactoryReset(Screen):
    module = "Screens.FactoryReset"
    entries = (None,)


class MessageBox(Screen):
    pass


class Question(MessageBox):
    entries = ("Yes", "No")

    def __init__(self):
        super().__init__()
        self.list = self.part.list


CLASSES = {kind.__name__: kind for kind in Screen.__subclasses__()} | {"Question": Question}


@functools.cache
def compiled(source):
    return compile(source, "<question>", "exec")


class Enigma2:
    """Stands for the fixture `screens`, and is its own `dut`."""

    def __init__(self):
        self.dut = self
        self.receiver = False
        self.said = []
        self.pressed = []
        self.crash_at = None  # the number of the key press that crashes it
        self.ends = False  # whether it is gone after a crash
        self.stop_at = None  # the same, for Ctrl-C
        self.memory = 100_000
        self.wrong_once = None
        self.start()

    def start(self):
        self.stack = [InfoBar()]
        self.crashed = False
        self.pressed_since_start = 0

    # As `dut`

    def versions(self):
        return {"commit": "0" * 40}

    def say(self, text):
        self.said.append(text)

    def python(self, source):
        for kind in CLASSES.values():
            kind.__module__ = kind.module
        names = {"session": types.SimpleNamespace(current_dialog=self.stack[-1])}
        exec(compiled(source), names)
        if "memory" in names["result"]:
            names["result"]["memory"] = self.memory
        return names["result"]

    # As `screens`

    def wait_until_started(self):
        if self.crashed and self.ends:
            raise TimeoutError("enigma2 is gone")
        self.crashed = False

    def stop_enigma2(self):
        self.stack = []

    def start_enigma2(self):
        self.start()

    def current(self):
        if self.crashed:
            raise Enigma2Crash(Crash("/tmp/crash.log", "KeyError: 'menu'", "a.py:1", "Traceback"))
        return OpenScreen(self, self.stack[-1])


class OpenScreen:
    def __init__(self, enigma2, dialog):
        self.enigma2 = enigma2
        self.dialog = dialog

    def press(self, name, long=False):
        enigma2, dialog = self.enigma2, self.dialog
        if enigma2.wrong_once:
            enigma2.stack.append(CLASSES[enigma2.wrong_once]())
            enigma2.wrong_once = None
        if enigma2.stack[-1] is not dialog:
            raise WrongScreen("another screen is open")
        enigma2.pressed_since_start += 1
        if enigma2.pressed_since_start == enigma2.stop_at:
            raise KeyboardInterrupt
        enigma2.pressed.append((type(dialog).__name__, dialog.row, name))
        enigma2.crashed = enigma2.pressed_since_start == enigma2.crash_at
        if name == "menu":
            enigma2.stack.append(Menu())
        elif name == "exit" and len(enigma2.stack) > 1:
            enigma2.stack.pop()
        elif name in ("up", "down") and dialog.entries:
            dialog.row = (dialog.row + (1 if name == "down" else -1)) % len(dialog.entries)
        elif name == "ok" and dialog.entries and dialog.entries[dialog.row] in CLASSES:
            enigma2.stack.append(CLASSES[dialog.entries[dialog.row]]())


@pytest.fixture
def enigma2():
    return Enigma2()
