# SPDX-License-Identifier: GPL-2.0-or-later
"""A slot: taking it, waiting for it, losing it and what stays after a restart."""

import json
import threading
import time

import pytest

from dvb_testfarm import queue
from dvb_testfarm.outcome import NoResult, Reason
from dvb_testfarm.queue import Queue

AN_HOUR = 3600


def taken(folder):
    return [(one.name, sorted(one.sources)) for one in Queue(folder).tickets() if one.begin]


def crashed(folder, *sources, **options):
    """Take a slot as a round that then stops without a word, as after a power cut."""
    slot = Queue(folder).slot(*sources, **options)
    slot.acquire()
    slot.keeper.stop()
    return slot


def in_background(work):
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def until(true):
    limit = time.monotonic() + 10
    while not true():
        assert time.monotonic() < limit, "it did not happen"
        time.sleep(0.01)


# One round


def test_a_slot_has_a_name_and_an_end(folder, clock):
    with Queue(folder).slot("dish", name="nightly", minutes=20):
        (one,) = Queue(folder).tickets()
        assert (one.name, one.sources, one.begin) == ("nightly", {"dish": False}, clock())
        assert one.end == clock() + 20 * 60
    assert Queue(folder).tickets() == []


def test_it_is_given_back_after_an_error(folder, clock):
    with pytest.raises(ZeroDivisionError), Queue(folder).slot("dish", name="a"):
        raise ZeroDivisionError
    assert Queue(folder).tickets() == []


def test_a_name_without_anything_a_terminal_acts_on(folder, clock):
    with Queue(folder).slot("dish", name="a\x1b[2J\nb" + "x" * 100):
        (one,) = Queue(folder).tickets()
        assert one.name.isprintable()
        assert len(one.name) <= 60


@pytest.mark.parametrize(
    "wrong",
    [
        {"priority": "urgent"},
        {"minutes": 0},
        {"minutes": float("nan")},
        {"wait": -1},
        {"sources": ()},
    ],
)
def test_options_that_are_refused(folder, clock, wrong):
    sources = wrong.pop("sources", ("dish",))
    with pytest.raises(ValueError):
        Queue(folder).slot(*sources, name="a", **wrong)


# A second round


def test_a_second_round_has_no_result(folder, clock):
    with Queue(folder).slot("dish", name="nightly"):
        with pytest.raises(NoResult) as error, Queue(folder).slot("dish", name="b"):
            pass
        assert error.value.reason == Reason.BUSY
        end = time.strftime("%H:%M", time.gmtime(clock() + 900))
        assert error.value.detail == f"dish is used by nightly until {end} UTC"
        assert [one.name for one in Queue(folder).tickets()] == ["nightly"]


def test_another_source_is_free(folder, clock):
    with Queue(folder).slot("dish", name="a"), Queue(folder).slot("receiver", name="b"):
        assert taken(folder) == [("a", ["dish"]), ("b", ["receiver"])]


def test_all_sources_or_none(folder, clock):
    with Queue(folder).slot("dish", name="a"):
        with pytest.raises(NoResult), Queue(folder).slot("receiver", "dish", name="b"):
            pass
        with Queue(folder).slot("receiver", name="c"):
            pass


def test_a_second_round_waits(folder, clock):
    first = Queue(folder).slot("dish", name="a")
    first.acquire()
    done = []

    def second():
        with Queue(folder).slot("dish", name="b", wait=60):
            done.append(taken(folder))

    thread = in_background(second)
    until(lambda: len(Queue(folder).tickets()) == 2)
    assert done == []
    first.release()
    thread.join(10)
    assert done == [[("b", ["dish"])]]


def test_they_start_in_the_order_of_the_queue(folder, clock):
    first = Queue(folder).slot("dish", name="first")
    first.acquire()
    order, threads = [], []

    def work(name, priority):
        with Queue(folder).slot("dish", name=name, priority=priority, wait=60):
            order.append(name)

    wanted = [("low", "low"), ("one", "normal"), ("two", "normal"), ("high", "high")]
    for count, given in enumerate(wanted, 2):
        threads.append(in_background(lambda given=given: work(*given)))
        until(lambda count=count: len(Queue(folder).tickets()) == count)
    listed = [one.name for one in Queue(folder).tickets()]
    assert listed == ["first", "high", "one", "two", "low"]
    first.release()
    for thread in threads:
        thread.join(10)
    assert order == ["high", "one", "two", "low"]


def test_who_is_first_although_the_source_is_free(folder, clock):
    """The first in the queue has not looked yet; nobody slips in before it."""
    first = Queue(folder).slot("dish", name="a")
    first.acquire()
    waiting = Queue(folder).slot("dish", name="b", priority="high")
    waiting.ask()
    first.release()
    with pytest.raises(NoResult, match="b goes first for dish"):
        Queue(folder).slot("dish", name="c").acquire()


def test_who_stops_waiting_leaves_the_queue(folder, clock, monkeypatch):
    def ctrl_c(seconds):
        raise KeyboardInterrupt

    with Queue(folder).slot("dish", name="a"):
        monkeypatch.setattr(queue.time, "sleep", ctrl_c)
        with pytest.raises(KeyboardInterrupt):
            Queue(folder).slot("dish", name="b", wait=60).acquire()
        assert [one.name for one in Queue(folder).tickets()] == ["a"]


def test_who_waited_and_crashed_keeps_nobody_waiting(folder, clock):
    Queue(folder).slot("dish", name="gone", priority="high").ask()
    with pytest.raises(NoResult):
        Queue(folder).slot("dish", name="b").acquire()
    clock.move(queue.WAITING + queue.MARGIN + 1)
    with Queue(folder).slot("dish", name="b"):
        pass


# After a crash or a restart


def test_it_survives_a_restart_and_then_expires(folder, clock):
    """Only the files in the folder are left; everything is read from there again."""
    crashed(folder, "dish", name="nightly", minutes=15)
    clock.move(14 * 60)
    assert taken(folder) == [("nightly", ["dish"])]
    with pytest.raises(NoResult, match="used by nightly"):
        Queue(folder).slot("dish", name="b").acquire()

    clock.move(60 + queue.MARGIN + 1)
    assert Queue(folder).tickets() == []
    with Queue(folder).slot("dish", name="b") as slot:
        assert slot.remark == "a round of nightly was never finished; its slot on dish had expired"


def test_an_expired_slot_that_nobody_takes_over_is_forgotten_after_a_day(folder, clock):
    crashed(folder, "dish", name="a")

    def numbers():
        return [one.number for one in Queue(folder).read().tickets]

    clock.move(AN_HOUR)
    with Queue(folder).slot("receiver", name="b"):
        assert numbers() == [1, 2]
    clock.move(queue.FORGET)
    with Queue(folder).slot("receiver", name="c"):
        assert numbers() == [3]


def test_it_is_extended_while_the_round_runs(folder, clock, monkeypatch):
    monkeypatch.setattr(queue, "EXTEND", 1000)  # often enough for a test
    with Queue(folder).slot("dish", name="a", minutes=0.5):
        clock.move(AN_HOUR)
        until(lambda: taken(folder) == [("a", ["dish"])])
        assert Queue(folder).tickets()[0].end == clock() + 30


def test_a_number_is_never_used_twice(folder, clock):
    """Also when the queue was empty in between."""
    numbers = []
    for name in "ab":
        with Queue(folder).slot("dish", name=name):
            numbers.append(Queue(folder).tickets()[0].number)
    assert numbers == [1, 2]


# A computer that slept


def test_nobody_took_it_while_this_computer_slept(folder, clock):
    slot = crashed(folder, "dish", name="a")
    clock.move(AN_HOUR)
    with Queue(folder).slot("receiver", name="b"):
        slot.confirm()
        assert taken(folder) == [("a", ["dish"]), ("b", ["receiver"])]
    slot.release()


def test_somebody_else_took_it(folder, clock):
    slot = crashed(folder, "dish", name="a")
    clock.move(AN_HOUR)
    with Queue(folder).slot("dish", name="b"):
        with pytest.raises(NoResult, match="lost during the round.*dish") as error:
            slot.confirm()
        assert (error.value.reason, error.value.repeat) == (Reason.BUSY, False)
        with pytest.raises(NoResult, match="lost during the round"):
            slot.release()
        assert taken(folder) == [("b", ["dish"])]


def test_it_was_taken_and_given_back(folder, clock):
    """It is free again, but the round was not alone."""
    slot = crashed(folder, "dish", name="a")
    clock.move(AN_HOUR)
    with Queue(folder).slot("dish", name="b"):
        pass
    with pytest.raises(NoResult, match="lost during the round"):
        slot.release()


def test_a_lost_slot_does_not_hide_the_error_of_the_round(folder, clock):
    slot = Queue(folder).slot("dish", name="a")
    with pytest.raises(ZeroDivisionError) as error, slot:
        slot.keeper.stop()
        clock.move(AN_HOUR)
        with Queue(folder).slot("dish", name="b"):
            pass
        raise ZeroDivisionError
    assert "lost during the round" in str(error.value.__notes__)


# The folder


@pytest.mark.parametrize("kind", ["tmpfs", "ramfs"])
def test_a_folder_that_does_not_survive_a_restart(folder, clock, on_a_disk, kind):
    on_a_disk.write_text(f"disk / ext4 rw 0 0\nmemory {folder.parent} {kind} rw 0 0\n")
    with pytest.raises(NoResult, match="does not survive a restart") as error:
        Queue(folder).slot("dish", name="a").acquire()
    assert error.value.repeat is False
    assert not folder.exists()


def test_a_folder_in_memory_with_a_space(tmp_path, clock, on_a_disk):
    folder = tmp_path / "my queue"
    mount = str(folder).replace(" ", "\\040")
    on_a_disk.write_text(f"disk / ext4 rw 0 0\nmemory {mount} tmpfs rw 0 0\n")
    with pytest.raises(NoResult, match="does not survive a restart"):
        Queue(folder).slot("dish", name="a").acquire()


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{",
        "[]",
        '{"format": 2, "number": 0, "tickets": []}',
        '{"format": 1, "number": 0, "tickets": [{}]}',
    ],
)
def test_a_file_that_cannot_be_read_is_left_alone(folder, clock, text):
    """It may hold the slots of others, so nobody starts and nothing is overwritten."""
    folder.mkdir()
    path = folder / queue.NAME
    path.write_text(text)
    with pytest.raises(NoResult, match=f"remove .*{queue.NAME}"):
        Queue(folder).slot("dish", name="a").acquire()
    assert path.read_text() == text


def test_a_folder_that_cannot_be_written(folder, clock):
    folder.write_text("this is a file")
    with pytest.raises(NoResult, match="cannot be used"):
        Queue(folder).slot("dish", name="a").acquire()


def test_a_change_that_takes_too_long(folder, clock, monkeypatch):
    monkeypatch.setattr(queue, "PATIENCE", 0.05)
    slot = Queue(folder)
    with slot.change(), pytest.raises(NoResult, match="cannot be used"):
        Queue(folder).slot("dish", name="a").acquire()


def test_what_is_in_the_file(folder, clock):
    """Another program may read it, such as one that shows the queue."""
    with Queue(folder).slot("dish", "docker:shared", name="a", priority="high"):
        data = json.loads((folder / queue.NAME).read_text())
        (one,) = data["tickets"]
        assert len(one.pop("id")) == 32
        assert (data["format"], data["number"]) == (1, 1)
        assert one == {
            "name": "a",
            "sources": {"dish": False, "docker": True},
            "priority": "high",
            "number": 1,
            "asked": clock(),
            "begin": clock(),
            "end": clock() + 900,
        }
