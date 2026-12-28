# SPDX-License-Identifier: GPL-2.0-or-later
"""A folder with devices, tests and a plan, as in somebody's own repository."""

import pytest

from dvb_testfarm import queue

DEVICES = """\
devices:
  alpha:
    kind: receiver
    model: vusolo4k
    address: 192.0.2.10
  beta:
    kind: receiver
    model: something-of-my-own
    address: 192.0.2.11
  desk:
    kind: pc
"""


class Farm:
    def __init__(self, folder):
        self.folder = folder
        self.queue = folder / "queue"
        self.out = folder / "out"
        self.write("devices.yaml", DEVICES)

    def write(self, name, text):
        (self.folder / name).write_text(text, encoding="utf-8")

    def plan(self, text):
        self.write("rounds.yaml", f"queue: {self.queue}\n{text}")

    def tests(self, text):
        self.write("test_it.py", text)

    def summary(self, name="by-hand"):
        return (self.out / name / "round.md").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def on_a_disk(monkeypatch, tmp_path):
    """The folder of a test may be in memory, which a queue refuses."""
    mounts = tmp_path / "mounts"
    mounts.write_text("disk / ext4 rw 0 0\n")
    monkeypatch.setattr(queue, "MOUNTS", mounts)


@pytest.fixture
def farm(tmp_path, monkeypatch):
    folder = tmp_path / "farm"
    folder.mkdir()
    monkeypatch.chdir(folder)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    return Farm(folder)
