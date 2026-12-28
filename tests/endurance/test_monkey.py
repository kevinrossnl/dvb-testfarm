# SPDX-License-Identifier: GPL-2.0-or-later
"""Random keys: the same for the same seed, never a dangerous one, and to be continued."""

import json
import re

import pytest

from dvb_testfarm import monkey
from dvb_testfarm.crash import Enigma2Crash
from dvb_testfarm.monkey import KEYS, Monkey, Round, Stuck, key


def keys_of(path):
    """Return what the journal says about every key: its number and its name."""
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    return [(one["key"], one.get("press") or one["left_out"]) for one in lines if "key" in one]


# The keys


def test_same_seed_gives_same_keys():
    # Written out, so that another version of Python cannot change them unnoticed.
    assert [key(1, number)[0] for number in range(1, 11)] == TEN_KEYS
    assert [key(2, number)[0] for number in range(1, 11)] != TEN_KEYS


TEN_KEYS = ["left", "down", "ok", "channelup", "down", "channelup", "menu", "menu", "green", "red"]


def test_every_key_comes():
    seen = {key("all", number) for number in range(1, 5001)}

    assert {name for name, _ in seen} == set(KEYS)
    assert {long for _, long in seen} == {True, False}


def test_no_key_that_annoys_or_ends_the_round():
    assert not {"power", "mute", "volumeup", "volumedown", "record"} & set(KEYS)


def test_two_rounds_do_the_same(enigma2):
    Monkey(enigma2, seed=5).run(keys=300)
    first, enigma2.pressed = enigma2.pressed, []
    enigma2.start()

    Monkey(enigma2, seed=5).run(keys=300)

    assert len(first) > 100
    assert enigma2.pressed == first


# What it stays away from


def test_nothing_dangerous_is_chosen(enigma2):
    done = Monkey(enigma2, seed=3).run(keys=2000)

    assert {"Menu mainmenu", "Setup", "Plugins", "Harmless", "Question"} <= set(done.screens)
    assert "FactoryReset" not in done.screens
    assert "the chosen line: Factory" in done.avoided
    assert ("Menu", 3, "down") in enigma2.pressed  # it was on that line
    on_questions = {name for screen, _, name in enigma2.pressed if screen == "Question"}
    assert on_questions == {"up", "down", "left", "right", "exit"}


def test_a_number_does_not_choose_a_dangerous_line(enigma2):
    Monkey(enigma2, seed=3).run(keys=2000)

    assert not [name for screen, _, name in enigma2.pressed if screen == "Menu" and name in "0123"]
    assert [name for screen, _, name in enigma2.pressed if screen == "Setup" and name in "0123"]


def test_leaves_a_dangerous_screen_that_opened_by_itself(enigma2):
    enigma2.wrong_once = "FactoryReset"

    done = Monkey(enigma2, seed=3).run(keys=200)

    assert {name for screen, _, name in enigma2.pressed if screen == "FactoryReset"} == {"exit"}
    assert done.screens["FactoryReset"] == 1


def test_a_dangerous_screen_that_does_not_close(enigma2):
    # The screen at the bottom does not close in this enigma2.
    enigma2.stack = [type("FlashManager", (type(enigma2.stack[0]),), {})()]

    with pytest.raises(Stuck, match="FlashManager stays open"):
        Monkey(enigma2, seed=3).run(keys=2000)

    assert {name for _, _, name in enigma2.pressed} == {"exit"}


def test_nothing_is_avoided_when_asked(enigma2):
    done = Monkey(enigma2, seed=3, avoid=None).run(keys=2000)

    assert "FactoryReset" in done.screens


def test_not_on_a_receiver(enigma2):
    enigma2.receiver = True

    with pytest.raises(ValueError, match="not for a receiver"):
        Monkey(enigma2, seed=3).run(keys=5)

    assert not enigma2.pressed


def test_the_picture_is_not_what_it_is_made_of(enigma2):
    assert not Monkey(enigma2, seed=1)._look()[1]["screen"]


@pytest.mark.parametrize(
    "text",
    [
        "Screens.FlashManager.FlashManager",
        "FactoryReset",
        "MultiBootManager",
        "HarddiskFormatSelection",
        "Format",
        "software_manager",
        "restore_system",
        "TryQuitMainloop",
        "deep_standby",
        "Screens.Console.Console",
        "Opkg",
    ],
)
def test_dangerous_names(text):
    assert re.search(monkey.AVOID, text, re.IGNORECASE)


@pytest.mark.parametrize(
    "text",
    ["Screens.Information.InformationMemory", "InfoBar", "Setup", "description", "Presets"],
)
def test_harmless_names(text):
    assert not re.search(monkey.AVOID, text, re.IGNORECASE)


def test_what_a_menu_opens_counts_in_every_language(enigma2):
    menu = enigma2.stack[0]
    opens = type("boundFunction", (), {})()
    opens.fnc, opens.args = print, (("Screens.FlashManager", "FlashManager, "),)
    menu.menuList = [("Afbeelding plaatsen", opens, "image_online", 5)]
    menu.part.list = [("Afbeelding plaatsen", "image_online")]

    seen = Monkey(enigma2, seed=1)._look()[1]

    assert seen["chosen"] == "Flash"


# A crash


def test_crash_ends_the_round_and_says_how_to_repeat_it(enigma2, tmp_path):
    enigma2.crash_at = 150
    journal = tmp_path / "round.jsonl"

    with pytest.raises(Enigma2Crash) as caught:
        Monkey(enigma2, seed=7, journal=journal).run(minutes=60)

    note = "\n".join(caught.value.__notes__)
    last = keys_of(journal)[-1]
    assert f"  {last[0]}: " in note and last[1].upper() in note
    assert f"Monkey(screens, seed=7).run(first=1, keys={last[0]})" in note
    end = json.loads(journal.read_text().splitlines()[-1])
    assert end["end"] == "crash" and "KeyError: 'menu'" in end["error"]
    assert len(enigma2.pressed) == 150

    enigma2.start()
    with pytest.raises(Enigma2Crash):
        Monkey(enigma2, seed=7).run(first=1, keys=last[0])


def test_after_a_crash_a_new_round_begins(enigma2, tmp_path):
    enigma2.crash_at = 20
    journal = tmp_path / "round.jsonl"
    with pytest.raises(Enigma2Crash):
        Monkey(enigma2, seed=7, journal=journal).run(keys=100)
    crashed = journal.read_text()
    enigma2.crash_at = None
    enigma2.start()

    done = Monkey(enigma2, seed=7, journal=journal).run(keys=100)

    assert done.pressed + done.skipped == 100
    assert (tmp_path / "round.jsonl.previous").read_text() == crashed


@pytest.mark.parametrize("ends", [False, True])
def test_a_known_crash_does_not_end_the_round(enigma2, tmp_path, ends):
    enigma2.crash_at, enigma2.ends = 30, ends
    journal = tmp_path / "round.jsonl"

    done = Monkey(enigma2, seed=7, journal=journal, known="at a.py:1").run(keys=50)

    assert done.known == {"KeyError: 'menu' at a.py:1": 1}
    assert done.pressed + done.skipped == 50
    assert "known crash, 1 x: KeyError: 'menu' at a.py:1" in done.summary()
    assert done.restarts == ends
    assert done.first == 1  # what the keys before it changed is still there
    line = next(line for line in journal.read_text().splitlines() if '"known"' in line)
    assert "Traceback" in json.loads(line)["details"]


def test_another_crash_does_end_it(enigma2):
    enigma2.crash_at = 30

    with pytest.raises(Enigma2Crash):
        Monkey(enigma2, seed=7, known=["at b.py:1"]).run(keys=50)


# Going on


def test_goes_on_after_an_interruption(enigma2, tmp_path):
    whole, broken = tmp_path / "whole.jsonl", tmp_path / "broken.jsonl"
    Monkey(enigma2, seed=9, journal=whole).run(keys=400)
    enigma2.start()
    enigma2.stop_at = 80
    with pytest.raises(KeyboardInterrupt):
        Monkey(enigma2, seed=9, journal=broken).run(keys=400)
    before = keys_of(broken)
    with broken.open("a") as file:
        file.write('{"key": 9')  # the power went off in the middle of a line
    enigma2.stop_at = None
    enigma2.start()

    done = Monkey(enigma2, seed=9, journal=broken).run(keys=400)

    assert 80 <= len(before) < 400
    assert keys_of(broken) == keys_of(whole)
    assert done.pressed + done.skipped == 400
    assert done.first == len(before) + 1  # enigma2 is new since then
    assert f"going on after key {len(before)}, 0 minutes done" in enigma2.said


def test_minutes_of_before_count(enigma2, tmp_path, monkeypatch):
    clock = iter(range(0, 100_000, 10))  # every look at the clock is 10 s later
    monkeypatch.setattr(monkey.time, "monotonic", lambda: next(clock))
    journal = tmp_path / "round.jsonl"
    enigma2.stop_at = 60
    with pytest.raises(KeyboardInterrupt):
        Monkey(enigma2, seed=9, journal=journal).run(minutes=60)
    before = json.loads(journal.read_text().splitlines()[-1])["at"]
    enigma2.stop_at = None

    done = Monkey(enigma2, seed=9, journal=journal).run(minutes=60)

    assert 600 < before < 3600
    assert 3600 <= done.seconds < 3700


@pytest.mark.parametrize("change", ["seed", "version"])
def test_does_not_go_on_with_another_round(enigma2, tmp_path, monkeypatch, change):
    journal = tmp_path / "round.jsonl"
    enigma2.stop_at = 20
    with pytest.raises(KeyboardInterrupt):
        Monkey(enigma2, seed=1, journal=journal).run(keys=100)
    enigma2.stop_at = None
    if change == "version":
        monkeypatch.setattr(enigma2, "versions", lambda: {"commit": "1" * 40})

    done = Monkey(enigma2, seed=2 if change == "seed" else 1, journal=journal).run(keys=100)

    assert done.pressed + done.skipped == 100
    assert keys_of(journal)[0][0] == 1


def test_a_file_that_is_no_journal_stays(enigma2, tmp_path):
    other = tmp_path / "other.json"
    other.write_text('{"important": 1}\n')

    with pytest.raises(ValueError, match="not the journal"):
        Monkey(enigma2, seed=1, journal=other).run(keys=1)

    assert other.read_text() == '{"important": 1}\n'


def test_minutes_or_keys(enigma2):
    with pytest.raises(ValueError, match="either"):
        Monkey(enigma2, seed=1).run()


# Memory


def samples(sizes, process=1):
    done = Round(1)
    for number, size in enumerate(sizes):
        done.take(
            {
                "process": process,
                "from": 1,
                "memory": size * 1024,
                "processor": 1.0,
                "files": 9,
                "number": number,
                "at": number * 60,
            }
        )
    return done


def test_growth_counts_the_second_half():
    assert samples([50, 80, 90, 100, 100, 100, 100, 100, 100, 100]).growth == pytest.approx(0)
    assert samples([100 + minute for minute in range(20)]).growth == pytest.approx(60)
    assert samples([100, 101]).growth is None


def test_memory_over_time(enigma2, monkeypatch):
    clock = iter(range(0, 100_000, 10))
    monkeypatch.setattr(monkey.time, "monotonic", lambda: next(clock))

    done = Monkey(enigma2, seed=4).run(minutes=30)

    times = [one["at"] for one in done.usage]
    assert 40 <= len(times) <= 62
    assert max(after - before for before, after in zip(times, times[1:], strict=False)) <= 60
    assert "98 MB at first, 98 MB at the end" in done.summary()
    assert len(done.table().splitlines()) == len(times) + 1
