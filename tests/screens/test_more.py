# SPDX-License-Identifier: GPL-2.0-or-later
"""Whole lists, windows without keys, typing, and the picture that stays open."""

import pytest

from dvb_testfarm.report import evidence
from dvb_testfarm.screens import Line, WrongScreen

from .fake_enigma2 import ChannelSelection, InfoBar, Menu, Setting, Toast


@pytest.fixture
def session(fake_screens):
    return fake_screens.dut.session


@pytest.fixture
def settings(session):
    """A list with settings; the first one is chosen."""
    menu = session.current_dialog
    menu.list = [("Port", Setting(), "Where it listens"), ("Name", Setting("me")), ("A title",)]
    return menu.list


def test_every_line_with_its_help(fake_screens, settings):
    lines = fake_screens.current().lines()

    assert lines == [
        Line(("Port", ""), "Where it listens"),
        Line(("Name", "me")),
        Line(("A title",)),
    ]
    assert [(line.text, line.value) for line in lines][1:] == [("Name", "me"), ("A title", None)]


def test_lines_of_other_lists(fake_screens, session):
    assert [line.text for line in fake_screens.current().lines()] == ["one", "two", "three"]

    menu = session.current_dialog
    menu.list, menu.count, menu.getCurrent = None, lambda: 3, lambda: ("x",)
    with pytest.raises(ValueError, match="does not give its lines"):
        fake_screens.current().lines()


def test_windows_without_keys(fake_screens, session):
    windows = [
        Toast(session, "Hello"),
        Toast(session, "hidden", shown=False),
        Toast(session, "on the front", desktop="another"),
    ]

    (window,) = fake_screens.windows()
    assert (window.name, window.texts, window.cut_off) == ("Toast", {"text": "Hello"}, [])
    assert fake_screens.window("Toast") == window

    windows[0].shown = False
    windows[1].shown = True
    with pytest.raises(WrongScreen, match="expected the window Other .* that show: Toast"):
        fake_screens.window("Other", timeout=0)


def test_typing(fake_screens, settings):
    screen = fake_screens.current()

    screen.type("12").type("3")

    assert settings[0][1].value == "123"
    with pytest.raises(ValueError, match="did not take 'x', letter 2 of '4x5'"):
        screen.type("4x5")
    for wrong in ("", 5):
        with pytest.raises(ValueError, match="as text"):
            screen.type(wrong)


def test_typing_in_another_screen(fake_screens, settings):
    screen = fake_screens.current()
    screen.press("ok")

    with pytest.raises(WrongScreen, match="cannot type '1'.* Message 'Question' is open"):
        screen.type("1")
    assert settings[0][1].value == ""


def test_keys_in_one_step(fake_screens, session):
    questions = []
    python = fake_screens.dut.python
    fake_screens.dut.python = lambda *words, **more: questions.append(1) or python(*words, **more)
    evidence.RECORDER.begin()

    fake_screens.current()
    before = len(questions)
    view = fake_screens.current().press("down", "down", at_once=True)

    assert len(questions) == before + 2
    assert view.read().row == 2
    assert len(evidence.RECORDER.end()) == 2


def test_keys_in_one_step_stop_at_another_screen(fake_screens, session):
    menu = session.current_dialog

    with pytest.raises(WrongScreen, match="cannot press DOWN: .*Message 'Question' is open"):
        fake_screens.current().press("down", "ok", "down", "down", at_once=True)

    assert menu.index == 1
    assert session.current_dialog.index == 0


def test_the_picture_that_stays_open(fake_screens, session, monkeypatch):
    session.stack[:] = [InfoBar(session)]
    session.open(Menu, "Main Menu", ("one",), "mainmenu")
    session.open(ChannelSelection)

    assert fake_screens.main(quiet=0).name == "InfoBar"
    assert len(session.stack) == 1


def test_channels_that_open_a_moment_later(fake_screens, session):
    session.stack[:] = [InfoBar(session)]
    python, asked = fake_screens.dut.python, []

    def later(*words, **more):
        asked.append(1)
        if len(asked) == 3:
            session.open(ChannelSelection)
        return python(*words, **more)

    fake_screens.dut.python = later

    fake_screens.main(quiet=0.5)

    assert len(asked) > 3
    assert len(session.stack) == 1


def test_the_picture_that_does_not_come(fake_screens):
    with pytest.raises(WrongScreen, match="the picture did not stay open .* Menu 'Start' is open"):
        fake_screens.main(quiet=0, timeout=0.01)
