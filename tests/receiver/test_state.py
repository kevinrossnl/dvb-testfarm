# SPDX-License-Identifier: GPL-2.0-or-later
"""The state before and after: fingerprints and names, never the content."""

import json
import re

import pytest

from dvb_testfarm.state import differences, match, record
from dvb_testfarm.systems.enigma2 import Enigma2

from .conftest import SETTINGS

SECRETS = ("hunter2", "somebody", "4711")
VALUES = ("expert", "1700000000", "Favourites", "#NAME", "emmcflash0", "services")


@pytest.fixture
def after(ssh):
    before = record(ssh, Enigma2())
    return lambda expected=Enigma2.expected: differences(
        before, record(ssh, Enigma2(), before["salt"]), expected
    )


def test_no_difference_and_nothing_is_written(receiver, ssh):
    files = receiver.everything()
    before = record(ssh, Enigma2())

    assert differences(before, record(ssh, Enigma2(), before["salt"])) == []
    assert receiver.everything() == files


def test_it_holds_no_content(ssh):
    # A fingerprint is random: by chance it may hold any digits, also "4711".
    text = re.sub("[0-9a-f]{16,}", "", json.dumps(record(ssh, Enigma2())))

    assert "setting:config.usage.setup_level" in text
    assert [word for word in (*SECRETS, *VALUES) if word in text] == []


def test_the_same_value_looks_different_every_time(ssh):
    """Without this a short value could be looked up in a table."""
    first, second = record(ssh, Enigma2()), record(ssh, Enigma2(), salt="another")

    name = "setting:config.usage.setup_level"
    assert first["found"][name] != second["found"][name]
    name = "file:/etc/enigma2/lamedb"
    assert first["found"][name] != second["found"][name]


@pytest.mark.parametrize(
    ("path", "text", "name"),
    [
        (
            "etc/enigma2/settings",
            SETTINGS.replace("expert", "simple"),
            "setting:config.usage.setup_level (changed)",
        ),
        ("etc/enigma2/settings", SETTINGS + "config.new=1\n", "setting:config.new (new)"),
        ("etc/enigma2/lamedb", "other", "file:/etc/enigma2/lamedb (changed)"),
        ("etc/enigma2/a new file.tv", "x", "file:/etc/enigma2/a new file.tv (new)"),
        ("etc/enigma2/timers.xml", "x", "file:/etc/enigma2/timers.xml (changed)"),
        ("etc/tuxbox/satellites.xml", "x", "file:/etc/tuxbox/satellites.xml (changed)"),
        ("etc/image-version", "x", "file:/etc/image-version (changed)"),
        ("boot/STARTUP", "x", "file:/boot/STARTUP (changed)"),
        ("boot/STARTUP_ONCE", "x", "file:/boot/STARTUP_ONCE (new)"),
        ("proc/cmdline", "x", "file:/proc/cmdline (changed)"),
        ("proc/stb/avs/0/input", "aux\n", "standby:/proc/stb/avs/0/input (changed)"),
        ("var/lib/opkg/status", "Package: enigma2\nVersion: 2\n", "package:enigma2 (changed)"),
    ],
)
def test_what_changed(receiver, after, path, text, name):
    receiver.file(path, text)

    assert name in after()


def test_what_disappeared(receiver, after):
    (receiver.root / "etc/enigma2/bouquets.tv").unlink()

    assert after() == ["file:/etc/enigma2/bouquets.tv (gone)"]


def test_enigma2_that_stopped(receiver, after):
    receiver.file("proc/321/comm", "dropbear\n")

    assert after() == ["process:enigma2 (gone)"]


def test_a_secret_is_only_there_or_not(receiver, after):
    receiver.file("etc/enigma2/settings", SETTINGS.replace("hunter2", "other"))
    receiver.file("etc/enigma2/example/account.token", "other")
    assert after() == []

    (receiver.root / "etc/enigma2/example/account.token").unlink()
    assert after() == ["secret:/etc/enigma2/example/account.token (gone)"]


def test_changes_of_its_own_have_a_reason(receiver, after):
    receiver.file("etc/enigma2/settings", SETTINGS.replace("startCounter=7", "startCounter=8"))

    assert after() == []
    assert after(expected=()) == ["setting:config.misc.startCounter (changed)"]
    assert all(name and reason for name, reason in Enigma2.expected)


def test_the_user_adds_changes(receiver, after):
    receiver.file("etc/enigma2/settings", SETTINGS + "config.plugins.example.last=5\n")

    assert after((*Enigma2.expected, ("setting:config.plugins.example.*", "it counts"))) == []


def test_a_receiver_without_settings(receiver, ssh):
    (receiver.root / "etc/enigma2/settings").unlink()

    assert record(ssh, Enigma2())["found"]


@pytest.mark.parametrize(
    ("name", "pattern", "answer"),
    [("a.b", "a.b", True), ("a.bc", "a.b", False), ("a.bc", "a.*", True), ("a[1]", "a[1]", True)],
)
def test_only_a_star_is_special(name, pattern, answer):
    assert match(name, pattern) is answer


def test_many_files_do_not_take_long(receiver, ssh):
    """A receiver has hundreds of channel lists. Starting a program costs time there."""
    for number in range(300):
        receiver.file(f"etc/enigma2/userbouquet.{number}.tv", f"{number}")
    receiver.program("grep", f'echo >>"{receiver.home}/greps"; exec /usr/bin/grep "$@"')

    assert "file:/etc/enigma2/userbouquet.299.tv" in record(ssh, Enigma2())["found"]

    assert len((receiver.home / "greps").read_text()) < 10
