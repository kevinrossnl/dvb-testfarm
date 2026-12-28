# SPDX-License-Identifier: GPL-2.0-or-later
"""Waiting for something to happen, with a limit."""

import time

import pytest

from dvb_testfarm.wait import wait_until


class Clock:
    def __init__(self):
        self.now = 100.0
        self.pauses = []

    def sleep(self, seconds):
        self.pauses.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    return clock


def test_returns_the_answer_at_once(clock):
    assert wait_until(lambda: "ready", 10, "the menu") == "ready"
    assert clock.pauses == []


def test_waits_no_longer_than_needed(clock):
    assert wait_until(lambda: clock.now >= 102, 10, "the menu") is True
    assert clock.now == 102


def test_looks_once_more_at_the_limit(clock):
    assert wait_until(lambda: clock.now >= 101.2, 1.2, "the menu", interval=1) is True


def test_says_what_did_not_happen(clock):
    with pytest.raises(TimeoutError, match="waited 3 s for the menu; last answer: None"):
        wait_until(lambda: None, 3, "the menu")
    assert clock.now == 103


def test_errors_are_not_swallowed(clock):
    with pytest.raises(ZeroDivisionError):
        wait_until(lambda: 1 / 0, 3, "the menu")
