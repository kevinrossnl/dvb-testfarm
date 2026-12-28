# SPDX-License-Identifier: GPL-2.0-or-later
"""What was started is on disk, so that the next round can finish it."""

import stat
import subprocess
import sys

from dvb_testfarm.rounds import Round, unfinished


def test_a_round_that_ends_leaves_nothing(tmp_path):
    one = Round(tmp_path, "id1", "test_a")
    one.save(before={"found": {}})
    one.end()

    assert list(tmp_path.iterdir()) == []


def test_a_round_that_is_running_is_not_unfinished(tmp_path):
    one = Round(tmp_path, "id1", "test_a")

    assert unfinished(tmp_path) == []
    one.end()


def test_a_killed_round_is_found_with_its_state(tmp_path):
    script = f"""
import os, signal
from pathlib import Path
from dvb_testfarm.rounds import Round
one = Round(Path({str(tmp_path)!r}), "id1", "test_a")
one.save(before={{"found": {{"a": "1"}}}})
os.kill(os.getpid(), signal.SIGKILL)
"""
    subprocess.run([sys.executable, "-c", script])

    (old,) = unfinished(tmp_path)

    assert (old.id, old.test, old.before) == ("id1", "test_a", {"found": {"a": "1"}})
    assert unfinished(tmp_path) == []  # one round at a time cleans it up
    old.end()
    assert list(tmp_path.iterdir()) == []


def test_a_round_that_could_not_finish_is_found_in_the_same_run(tmp_path):
    one = Round(tmp_path, "id1", "test_a")
    one.leave()

    (old,) = unfinished(tmp_path)
    assert old.id == "id1"
    assert old.before is None


def test_a_damaged_file_is_not_forgotten(tmp_path):
    (tmp_path / "id1.json").write_text("{")

    (old,) = unfinished(tmp_path)

    assert (old.id, old.before) == ("id1", None)


def test_only_the_user_can_read_it(tmp_path):
    folder = tmp_path / "new"
    one = Round(folder, "id1", "test_a")

    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE((folder / "id1.json").stat().st_mode) == 0o600
    one.end()
