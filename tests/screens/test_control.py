# SPDX-License-Identifier: GPL-2.0-or-later
"""Keys go to the expected screen only, and a screen is read as it is."""

import pytest

from dvb_testfarm.crash import Enigma2Crash, Watch
from dvb_testfarm.report import evidence
from dvb_testfarm.screens import Description, Screens, WrongScreen
from dvb_testfarm.screens.descriptions import DESCRIPTIONS

from .fake_enigma2 import FakeReceiver


def keys(screens):
    return screens.dut.session.current_dialog.keys


def test_open_press_and_read(fake_screens):
    menu = fake_screens.open("second menu")
    menu.press("down")

    view = menu.read()
    assert (view.name, view.title) == ("Menu", "Second")
    assert (view.selected, view.row, view.rows) == ("b", 1, 2)
    assert view.texts == {"Title": "Second"}  # the icon is no text


def test_a_list_that_only_counts(fake_screens):
    menu = fake_screens.dut.session.current_dialog
    lines, menu.list = menu.list, None
    menu.count, menu.getCurrent = lambda: 3, lambda: lines[2]

    assert fake_screens.current().read().line == ("three",)
    assert fake_screens.current().read().rows == 3


def test_a_long_key(fake_screens):
    fake_screens.current().press("power", long=True)

    assert keys(fake_screens) == [("KEY_POWER", 0), ("KEY_POWER", 3), ("KEY_POWER", 1)]


def test_no_key_goes_to_another_screen(fake_screens):
    menu = fake_screens.open("second menu")
    menu.press("ok")

    with pytest.raises(WrongScreen) as error:
        menu.press("down")

    assert str(error.value) == (
        "cannot press DOWN: expected 'second menu' (NewMenu or Menu),"
        " but Message 'Question' is open: \"Really?\""
    )
    assert keys(fake_screens) == []


def test_the_keys_stop_when_the_screen_goes_away(fake_screens):
    with pytest.raises(WrongScreen, match="cannot press DOWN"):
        fake_screens.open("second menu").press("exit", "down")

    assert keys(fake_screens) == []


def test_a_screen_of_the_same_kind_is_another_screen(fake_screens):
    first = fake_screens.open("second menu")
    first.close()
    second = fake_screens.open("second menu")

    assert second.is_open() and not first.is_open()
    with pytest.raises(WrongScreen):
        first.read()


def test_nothing_is_pressed_between_two_screens(fake_screens):
    menu = fake_screens.current()
    fake_screens.dut.session.in_exec = False

    with pytest.raises(WrongScreen):
        menu.press("down")

    assert keys(fake_screens) == []


def test_press_returns_the_screen_it_opens(fake_screens):
    question = Description("question", shows="Message")

    assert fake_screens.current().press("ok", opens=question).read().texts["text"] == "Really?"


def test_another_screen_than_expected_opens(fake_screens):
    with pytest.raises(WrongScreen, match="expected 'second menu' .* but Message 'Question'"):
        fake_screens.current().press("ok", opens="second menu", timeout=0.01)


def test_a_menu_with_another_purpose_does_not_fit(fake_screens):
    with pytest.raises(WrongScreen, match="but Menu 'Start' is open"):
        fake_screens.wait_for("second menu", timeout=0.01)


def test_mistakes_of_the_test(fake_screens):
    screen = fake_screens.current()
    with pytest.raises(ValueError, match="no description of a screen 'nothing'; known: .*timers"):
        fake_screens.open("nothing")
    with pytest.raises(ValueError, match="'timer log' .* does not say how to open"):
        fake_screens.open("timer log")
    with pytest.raises(ValueError, match="cannot press NOSUCH: enigma2 has no such key"):
        screen.press("nosuch")
    for wrong in ("KEY_OK", "", 5):
        with pytest.raises(ValueError, match="not the name of a key"):
            screen.press(wrong)
    with pytest.raises(ValueError, match="at least one key"):
        screen.press()


def test_mute_is_never_sent_to_a_receiver(make):
    make().current().press("mute")
    screens = make(FakeReceiver)

    with pytest.raises(ValueError, match="MUTE is never sent to a receiver"):
        screens.current().press("down", "mute")

    assert keys(screens) == []  # not even the key before it


def test_a_crash_is_told_once(fake_screens):
    screen = fake_screens.current()

    with pytest.raises(Enigma2Crash) as error:
        screen.press("5")

    assert error.value.crash.where == "Screens/Menu.py:571 in keyNumberGlobal"
    assert screen.read().title == "Start"


def test_an_older_crash_on_a_receiver_does_not_count(make):
    make(FakeReceiver).dut.session.crash()
    screens = make(FakeReceiver)

    assert screens.current()  # no crash
    screens.dut.session.crash()
    with pytest.raises(Enigma2Crash):
        screens.current()


def test_a_crash_while_a_new_place_started_counts(make):
    screens = make()
    screens.dut.session.crash()

    with pytest.raises(Enigma2Crash):
        Screens(screens.dut, Watch(screens.dut), screens.files).current()


def test_the_report_gets_the_steps_and_a_named_picture(fake_screens):
    evidence.RECORDER.begin()
    try:
        menu = fake_screens.open("second menu")
        menu.press("down")
        menu.picture()
        menu.picture("a menu")
    finally:
        found = evidence.RECORDER.end()

    assert [part.get("text", part.get("name")) for part in found] == [
        "open the screen second menu",
        "press DOWN",
        "a menu",
    ]


@pytest.mark.parametrize("description", DESCRIPTIONS.values(), ids=DESCRIPTIONS)
def test_every_description_is_python(description):
    compile(description.opens, "opens", "exec")
    if description.when:
        compile(description.when, "when", "eval")
    assert all(name.isidentifier() for name in description.classes)
