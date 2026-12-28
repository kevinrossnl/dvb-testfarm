# SPDX-License-Identifier: GPL-2.0-or-later
"""The check of a receiver: only when asked, reading only, and without its address."""

import json

import pytest

from dvb_testfarm.check import main

from .conftest import ADDRESS


@pytest.fixture
def check(receiver, keys, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    (keys / "login").chmod(0o600)
    device = {
        "kind": "receiver",
        "address": ADDRESS,
        "settings": {"key_file": str(keys / "login"), "known_hosts": str(keys / "known_hosts")},
    }
    (tmp_path / "devices.yaml").write_text(json.dumps({"devices": {"test-receiver": device}}))

    def run(*options):
        code = main(list(options))
        text = capsys.readouterr().out
        assert ADDRESS not in text
        return code, text

    return run


def test_a_receiver_is_left_alone_until_you_name_it(check, receiver):
    code, text = check()

    assert code == 0, text
    assert "not contacted; add --dut test-receiver" in text
    assert receiver.calls == []


def test_logging_in_changes_nothing(check, receiver):
    before = receiver.everything()

    code, text = check("--dut", "test-receiver")

    assert code == 0, text
    assert "the login works" in text and "healthy" in text
    assert receiver.everything() == before


@pytest.mark.parametrize(
    ("spoil", "message"),
    [
        (lambda receiver, keys: (receiver.home / "hostkey").write_text("OTHER"), "host key"),
        (lambda receiver, keys: (receiver.home / "login").write_text("OTHER"), "refused the login"),
        (lambda receiver, keys: receiver.fault("down"), "does not answer"),
        (lambda receiver, keys: (keys / "login").unlink(), "key_file: there is no such file"),
        (lambda receiver, keys: (keys / "login").chmod(0o644), "other users"),
        (lambda receiver, keys: receiver.record(), "a recording is running"),
    ],
    ids=["host key", "login key", "down", "no key", "open key", "recording"],
)
def test_what_is_wrong_is_told(check, receiver, keys, spoil, message):
    spoil(receiver, keys)

    code, text = check("--dut", "test-receiver")

    assert code == 1
    assert "WRONG  test-receiver (receiver): " in text and message in text
    assert "       -> " in text
