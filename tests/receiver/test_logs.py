# SPDX-License-Identifier: GPL-2.0-or-later
"""Only new lines, without anything private, and new errors stand out."""

import pytest

from dvb_testfarm.logs import Cleaner, errors, fetch, mark
from dvb_testfarm.systems.enigma2 import Enigma2

from .conftest import ADDRESS, ENIGMA2

TRACEBACK = """\
<  5001.123> [Example] about to fail
<  5001.200> Traceback (most recent call last):
<  5001.201>   File "/usr/lib/enigma2/python/Plugins/Extensions/Example/plugin.py", line 7, in go
<  5001.202>     return things["x"]
<  5001.203> KeyError: 'x'
<  5001.300> [Example] goes on
"""


@pytest.fixture
def new(ssh):
    before = mark(ssh, Enigma2())
    return lambda **more: fetch(ssh, Enigma2(), before, Cleaner([ADDRESS]), **more)


def test_nothing_new(new):
    logs, happened = new()

    assert logs == {}
    assert happened == []


def test_only_new_lines(receiver, new):
    receiver.add("home/root/logs/Enigma2-debug-1.log", "<  5001.000> [Example] new line\n")
    receiver.add("var/log/messages", "Jan  1 00:00:02 hiddentv user.info x: hello\n")

    logs, _ = new()

    assert logs == {
        "/home/root/logs/Enigma2-debug-1.log": "<  5001.000> [Example] new line\n",
        "/var/log/messages": "Jan  1 00:00:02 *** user.info x: hello\n",
    }


def test_a_new_file_is_new_from_the_first_line(receiver, new):
    receiver.file("home/root/logs/Enigma2-debug-2.log", "first\n")

    assert new()[0] == {"/home/root/logs/Enigma2-debug-2.log": "first\n"}


def test_a_log_that_was_rotated(receiver, new):
    log = receiver.root / "var/log/messages"
    receiver.add("var/log/messages", "last line of the old file\n")
    log.rename(log.with_name("messages.0"))
    receiver.file("var/log/messages", "first line of the new file\n")

    logs, _ = new()

    assert logs["/var/log/messages.0"] == "last line of the old file\n"
    assert logs["/var/log/messages"] == "first line of the new file\n"


def test_a_log_that_was_emptied(receiver, new):
    with (receiver.root / "var/log/messages").open("r+") as file:
        file.truncate()
        file.write("short\n")

    assert new()[0] == {"/var/log/messages": "short\n"}


def test_new_lines_of_the_kernel(receiver, new):
    (receiver.home / "dmesg").write_text(
        "[    1.000000] started\n[ 4999.5] just before\n[ 5002.100000] usb 1-1: new device\n"
    )

    assert new()[0] == {"kernel": "[ 5002.100000] usb 1-1: new device\n"}


def test_a_long_log_is_cut_at_the_begin(receiver, new):
    receiver.add("var/log/messages", "x" * 5000 + "\nthe end\n")

    text = new(largest=100)[0]["/var/log/messages"]

    assert text.startswith("(the first part is left out)\n")
    assert text.endswith("the end\n")
    assert len(text) < 200


def test_enigma2_or_the_receiver_restarted(receiver, new):
    stat = receiver.root / f"proc/{ENIGMA2}/stat"
    stat.write_text(stat.read_text().replace(" 2000 ", " 400000 "))
    assert new()[1] == ["enigma2 was restarted"]

    receiver.file(f"proc/{ENIGMA2}/comm", "other\n")
    assert new()[1] == ["enigma2 stopped"]

    receiver.restart()
    assert new()[1] == ["the receiver was restarted"]


# Errors


def test_an_exception_is_one_error(receiver, new):
    receiver.add("home/root/logs/Enigma2-debug-1.log", TRACEBACK)

    assert errors(new()[0]) == ["new error in Enigma2-debug-1.log: KeyError: 'x'"]


@pytest.mark.parametrize(
    "line",
    [
        "enigma2[321]: segfault at 0 ip b6f sp bef error 4",
        "Out of memory: Kill process 321 (enigma2)",
        "Internal error: Oops: 17 [#1] SMP ARM",
        "EXT4-fs error (device mmcblk0p4): bad block",
        "end_request: I/O error, dev sda, sector 1",
    ],
)
def test_serious_lines(line):
    text = f"Jan  1 00:00:02 *** kern.err kernel: [ 5002.123456] {line}\n"

    assert errors({"/var/log/messages": text}) == [f"new error in messages: kernel: {line}"]


def test_the_same_error_counts_once_and_ordinary_lines_do_not():
    line = "segfault at 0"
    logs = {
        "/var/log/messages": f"Jan  1 00:00:02 *** kernel: {line}\n"
        f"Jan  1 00:00:03 *** kernel: {line}\nJan  1 00:00:03 *** x: 0 errors found\n",
    }

    assert errors(logs) == [f"new error in messages: kernel: {line} (2 times)"]


@pytest.mark.parametrize("time", ["13:20:01.8059 ", "2026-01-01 13:20:01.8059 "])
def test_an_error_in_a_log_with_the_time_of_day(time):
    lines = [time + line.partition("> ")[2] for line in TRACEBACK.splitlines()]

    assert errors({"enigma2.log": "\n".join(lines)}) == ["new error in enigma2.log: KeyError: 'x'"]


def test_a_new_crash_report(receiver, new):
    receiver.file("media/hdd/enigma2_crash_20260101.log", TRACEBACK)

    found = errors(new()[0])

    assert "new crash report: enigma2_crash_20260101.log" in found
    assert "new error in enigma2_crash_20260101.log: KeyError: 'x'" in found


def test_known_messages_are_left_out():
    logs = {
        "/var/log/messages": "kernel: segfault at 0\n<1.0> Traceback (most recent call last):\n"
    }
    logs["/var/log/messages"] += "<1.0>   File x\n<1.0> KeyError: 'known'\n"

    known = [("KeyError: 'known'", "example/plugin#1"), ("*segfault at*", "example/enigma2#2")]

    assert errors(logs, known) == []
    assert len(errors(logs, known[:1])) == 1


def test_an_exception_at_the_end_without_its_last_line():
    logs = {"a.log": "Traceback (most recent call last):\n  File x\n"}

    assert errors(logs) == ["new error in a.log: an exception without its last line"]


# Nothing private


@pytest.mark.parametrize(
    ("line", "clean"),
    [
        ("from 198.51.100.7:4711 to x", "from ***:4711 to x"),
        ("from 2001:db8::5 to x", "from *** to x"),
        ("mac 00:1D:EC:01:02:03.", "mac ***."),
        ("mail me@example.com now", "mail *** now"),
        ("get http://me:pw@example.com/a?b=c now", "get http://*** now"),
        ("get http%3a//example.com/live/me/pw/1", "get http%3a//***"),
        ("password=hunter2 x", "password=*** x"),
        ("'token': 'hunter2'", "'token': '***'"),
        ("config.x.setuppin=4711", "config.x.setuppin=***"),
        ("open /media/hdd/movie/2026 - A film.ts: ok", "open /media/hdd/movie/***.ts: ok"),
        ("id 0123456789abcdef0123456789abcdef", "id ***"),
        ("Authorization: Basic bWU6aHVudGVyMg==", "Authorization: ***"),
        ("{'Authorization': 'Bearer ab.cd', 'x': 1}", "{'Authorization': '***', 'x': 1}"),
        ("read C: example.com 12000 me hunter2 x", "read C: ***"),
        ("x\n-----BEGIN PRIVATE KEY-----\nab/cd\nef/gh\n-----END PRIVATE KEY-----\ny", "x\n***\ny"),
        ("-----BEGIN RSA PRIVATE KEY-----\nab/cd, and cut", "***"),
        ("ssh-ed25519 key SHA256:ab+cd/efgh0123456789ijkl from", "ssh-ed25519 key *** from"),
        ("host hiddentv, HIDDENTV and hiddentvs", "host ***, *** and hiddentvs"),
        ("12:34:56 1:0:19:283D:3FB:1:C00000:0:0:0: 1.2.3", None),
        ('  File "/usr/lib/x.py", line 1, in __init__', None),
    ],
)
def test_private_things(line, clean):
    assert Cleaner(["hiddentv"]).clean(line) == (clean or line)


def test_the_name_of_a_log_and_the_kernel(receiver, ssh):
    before = mark(ssh, Enigma2())
    receiver.file("var/log/messages.aunt-jo", "x\n")
    with (receiver.home / "dmesg").open("a") as file:
        file.write("[ 5001.000000] usb: disk of aunt jo\n")

    logs, _ = fetch(ssh, Enigma2(), before, Cleaner(["aunt-jo", "aunt jo"]))
    assert logs == {"/var/log/messages.***": "x\n", "kernel": "[ 5001.000000] usb: disk of ***\n"}


def test_words_of_the_user():
    assert Cleaner(["Aunt Jo", ""]).clean("timer of aunt jo.") == "timer of ***."


def test_the_name_of_the_receiver_is_removed(receiver, new):
    receiver.add("var/log/messages", f"hiddentv at {ADDRESS} says password=hunter2\n")

    assert new()[0] == {"/var/log/messages": "*** at *** says password=***\n"}
