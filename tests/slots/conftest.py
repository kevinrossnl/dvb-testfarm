# SPDX-License-Identifier: GPL-2.0-or-later
"""A queue in a folder, with a clock that the test moves."""

import pytest

from dvb_testfarm import queue


class Clock:
    def __init__(self):
        self.time = 1_800_000_000.0

    def __call__(self):
        return self.time

    def move(self, seconds):
        self.time += seconds


@pytest.fixture(autouse=True)
def on_a_disk(monkeypatch, tmp_path):
    """The folder of a test may be in memory, which a queue refuses."""
    mounts = tmp_path / "mounts"
    mounts.write_text("disk / ext4 rw 0 0\n")
    monkeypatch.setattr(queue, "MOUNTS", mounts)
    return mounts


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(queue, "now", clock)
    monkeypatch.setattr(queue, "POLL", 0.01)
    return clock


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "queue"
