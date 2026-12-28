# SPDX-License-Identifier: GPL-2.0-or-later
"""Whole rounds on a receiver that runs another system than enigma2."""

import re
import tarfile
import time

import pytest

from dvb_testfarm.needs import Impact, Need, Needs
from dvb_testfarm.outcome import NoResult, Reason

SAFE = Needs((Need.parse("system=lantern"),), impact=Impact.SAFE)
REVERSIBLE = Needs((Need.parse("system=lantern"),), impact=Impact.REVERSIBLE)
OF_ENIGMA2 = re.compile(r"enigma|openwebif|tuxbox|\binit [34]\b|@[A-Z]+@", re.IGNORECASE)


def of_enigma2(scripts):
    lines = [line for script in scripts for line in script.splitlines()]
    return [line for line in lines if OF_ENIGMA2.search(line)]


def controls(receiver):
    path = receiver.home / "control"
    return path.read_text().split() if path.exists() else []


def content(receiver, folder="etc/lantern/"):
    return {name: data for name, data in receiver.everything().items() if folder in name}


def test_a_safe_round(receiver, place, visit, scripts, tmp_path):
    before = receiver.everything()
    round = visit(place(), SAFE)
    assert round.start() == {"version": "3.1"}
    round.finish()

    assert round.remarks == []
    assert receiver.everything() == before
    assert controls(receiver) == []
    (backup,) = (tmp_path / "work/test-receiver/backups").iterdir()
    with tarfile.open(backup) as archive:
        assert "etc/lantern/channels" in archive.getnames()
        settings = archive.extractfile("etc/lantern/lantern.conf").read()
    assert settings == b"colour=red\nstarts=4\n"
    assert of_enigma2(scripts) == []


def test_a_reversible_round_puts_everything_back(receiver, place, visit, scripts):
    before = content(receiver)
    round = visit(place(), REVERSIBLE)
    round.start()
    dut = round.place
    dut.write("/etc/lantern/channels", b"three\n")
    dut.write("/etc/lantern/new", b"new\n")
    receiver.file("etc/lantern/lantern.conf", "colour=blue\nstarts=4\npassword=other\n")
    receiver.file("var/lantern/one.crash", "it broke\n")
    receiver.file("etc/lantern/guide.cache", "new\n")
    round.finish()

    assert round.remarks == []
    after = content(receiver)
    assert after.pop("etc/lantern/lantern.conf") == (
        b"colour=red\nstarts=5\npassword=hunter2secret\n"
    )
    assert after.pop("etc/lantern/guide.cache") == b"new\n"  # its own, so it is left alone
    assert after == {name: before[name] for name in after}
    assert len(after) == 1
    assert not (receiver.root / "var/lantern/one.crash").exists()
    assert [word for word in controls(receiver) if word in ("start", "stop")] == ["stop", "start"]
    assert of_enigma2(scripts) == []


def test_stop_and_start_by_the_test(receiver, place, visit):
    round = visit(place(), REVERSIBLE)
    round.start()
    round.place.stop_program()
    assert not (receiver.root / "proc/777/comm").exists()
    round.place.start_program()
    assert (receiver.root / "proc/777/comm").exists()
    round.place.restart()
    round.finish()


def test_standby_goes_through_the_system(receiver, place, visit):
    receiver.file("tmp/asleep", "")
    round = visit(place(), REVERSIBLE)
    round.start()
    round.finish()

    assert controls(receiver) == ["asleep", "stop", "start", "asleep", "sleep", "asleep"]
    assert (receiver.root / "tmp/asleep").exists()


def test_a_change_in_a_safe_test_is_noticed(receiver, place, visit):
    round = visit(place(), SAFE)
    round.start()
    receiver.file("etc/lantern/lantern.conf", "colour=blue\nstarts=9\npassword=other\n")
    receiver.file("usr/lib/lantern/glass", "broken glass\n")
    with pytest.raises(NoResult) as error:
        round.finish()

    assert error.value.reason is Reason.NOT_RESTORED
    assert "setting:colour (changed)" in error.value.detail
    assert "installed:/usr/lib/lantern/glass (changed)" in error.value.detail
    assert "setting:starts" not in error.value.detail


def busy_with_a_timer(receiver):
    receiver.file("etc/lantern/timers", f"{int(time.time()) + 300} {int(time.time()) + 900}\n")


def busy_with_a_recording(receiver):
    (receiver.root / "proc/777/fd").mkdir()
    (receiver.root / "proc/777/fd/42").symlink_to(receiver.root / "media/hdd/movie/a.ts")
    receiver.file("proc/777/fdinfo/42", "pos:\t1\nflags:\t0100001\n")


def busy_with_a_stream(receiver):
    receiver.add("proc/net/tcp", "   1: 0A0200C0:7A6B 140200C0:C350 01 0\n")


@pytest.mark.parametrize(
    ("happens", "text"),
    [
        (busy_with_a_timer, "a timer starts at"),
        (busy_with_a_recording, "a recording is running"),
        (busy_with_a_stream, "it streams to another device"),
    ],
)
def test_somebody_uses_it(receiver, place, visit, happens, text):
    happens(receiver)
    round = visit(place(), SAFE)
    with pytest.raises(NoResult, match=text) as error:
        round.start()
    round.finish()
    assert error.value.reason is Reason.BUSY


def test_the_ports_of_enigma2_say_nothing_here(receiver, place, visit):
    receiver.add("proc/net/tcp", "   1: 0A0200C0:1F41 140200C0:C350 01 0\n")
    round = visit(place(), SAFE)
    round.start()
    round.finish()


def test_a_program_that_does_not_run(receiver, place, visit):
    (receiver.root / "proc/777/comm").unlink()
    round = visit(place(), SAFE)
    with pytest.raises(NoResult, match="lantern is not running"):
        round.start()
    round.finish()


def test_its_own_logs(receiver, place, visit, capsys):
    round = visit(place(), SAFE)
    round.start()
    receiver.add("var/lantern/lantern.log", "a new line\n")
    round.finish()
    said = capsys.readouterr().out
    assert "device log /var/lantern/lantern.log a new line" in said
    assert "old line" not in said


def test_what_only_enigma2_has_says_so(receiver, place, visit):
    round = visit(place(), REVERSIBLE)
    round.start()
    with pytest.raises(NotImplementedError, match="lantern cannot run Python"):
        round.place.python("result = 1")
    round.finish()


def test_a_system_with_little_to_say(receiver, place, visit, monkeypatch):
    """Only what every system must have: the rest may be left out."""
    from dvb_testfarm.systems import System

    class Bare(System):
        name, program = "lantern", "lanternd"
        start, stop = "lantern-control start", "lantern-control stop"

    one = place()
    one.system = Bare()
    round = visit(one, SAFE)
    assert round.start() == {}
    round.finish()

    one = place()
    one.system = Bare()
    round = visit(one, REVERSIBLE)
    round.start()
    one.write("/etc/lantern/channels", b"three\n")
    round.finish()
    assert (receiver.root / "etc/lantern/channels").read_text() == "one\ntwo\n"
