# SPDX-License-Identifier: GPL-2.0-or-later
"""The command, in real processes: a whole round in a slot, and who is in the queue."""

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from dvb_testfarm.queue import NO_RESULT, Queue, main

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="signals")
# Leave a mark at the begin and the end, and see that nobody else is in between.
ALONE = """\
import os, sys, time
inside, order = sys.argv[1:3]
os.close(os.open(inside, os.O_CREAT | os.O_EXCL))
with open(order, "a") as file:
    file.write(sys.argv[3] + "\\n")
time.sleep(0.05)
os.unlink(inside)
"""


# The clock and the disk of a real process cannot be patched from here.
PROGRAM = """\
import sys
from pathlib import Path
from dvb_testfarm import queue
queue.MOUNTS = Path("no-such-file")
queue.POLL, queue.MARGIN = 0.05, 1
sys.exit(queue.main())
"""


def words(folder, *options, command=()):
    program = [sys.executable, "-c", PROGRAM, "run", f"--folder={folder}"]
    return [*program, *options, "--", *command]


def start(folder, *options, command=("sleep", "60")):
    return subprocess.Popen(
        words(folder, *options, command=command),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def until(true):
    limit = time.monotonic() + 30
    while not true():
        assert time.monotonic() < limit, "it did not happen"
        time.sleep(0.02)


def names(folder):
    return [one.name for one in Queue(folder).tickets()]


def test_the_exit_code_is_that_of_the_command(folder):
    exits = [sys.executable, "-c", "import sys; print('out'); sys.exit(5)"]
    done = subprocess.run(words(folder, "--source=dish", command=exits), capture_output=True)
    assert (done.returncode, done.stdout) == (5, b"out\n")
    assert names(folder) == []


def test_two_rounds(folder):
    first = start(folder, "--source=dish", "--name=nightly")
    until(lambda: names(folder) == ["nightly"])
    second = start(folder, "--source=dish", "--name=b", "--wait=0", command=["echo", "it ran"])
    out, _ = second.communicate(timeout=30)
    assert second.returncode == NO_RESULT
    assert out.startswith("no result: busy: dish is used by nightly until ")
    assert "it ran" not in out

    third = start(folder, "--source=dish", "--name=c", "--wait=30", command=["echo", "it ran"])
    until(lambda: names(folder) == ["nightly", "c"])
    first.send_signal(signal.SIGTERM)
    out, _ = third.communicate(timeout=30)
    assert (third.returncode, "it ran" in out) == (0, True)
    first.communicate(timeout=30)
    assert first.returncode == 128 + signal.SIGTERM
    assert names(folder) == []


def test_many_at_the_same_time(folder, tmp_path):
    """Every round finds the source empty, and none is left out."""
    inside, order = tmp_path / "inside", tmp_path / "order"
    rounds = []
    for number in range(8):
        command = [sys.executable, "-c", ALONE, str(inside), str(order), str(number)]
        rounds.append(start(folder, "--source=dish", "--wait=60", command=command))
    for one in rounds:
        out, _ = one.communicate(timeout=90)
        assert one.returncode == 0, out
    assert sorted(order.read_text().split()) == [str(number) for number in range(8)]


def test_a_round_that_is_killed(folder):
    """Nothing is cleaned up, as after a power cut. The slot stays, and then expires."""
    first = start(folder, "--source=dish", "--name=a", "--minutes=0.05", command=["sleep", "1"])
    until(lambda: names(folder) == ["a"])
    first.kill()
    first.communicate(timeout=30)
    assert names(folder) == ["a"]
    second = start(folder, "--source=dish", "--name=b", "--wait=30", command=["true"])
    out, _ = second.communicate(timeout=60)
    assert second.returncode == 0
    assert "a round of a was never finished" in out


def test_stopped_while_it_waits(folder):
    with Queue(folder).slot("dish", name="a"):
        waiting = start(folder, "--source=dish", "--name=b", "--wait=60")
        until(lambda: names(folder) == ["a", "b"])
        waiting.send_signal(signal.SIGTERM)
        waiting.communicate(timeout=30)
        assert waiting.returncode == 128 + signal.SIGTERM
        assert names(folder) == ["a"]


def test_a_slot_that_was_lost_is_no_result(folder, capsys):
    lose = f"import os; os.unlink({str(folder / 'queue.json')!r})"
    command = [sys.executable, "-c", lose]
    assert main(["run", f"--folder={folder}", "--source=dish", "--", *command]) == NO_RESULT
    assert "no result: busy: the slot was lost during the round" in capsys.readouterr().err


def test_the_program_that_calls_it_keeps_its_own_signals(folder):
    before = signal.getsignal(signal.SIGTERM)
    main(["run", f"--folder={folder}", "--source=dish", "--", "true"])
    assert signal.getsignal(signal.SIGTERM) is before


def test_a_lost_slot_does_not_hide_that_the_command_failed(folder, capsys):
    lose = f"import os, sys; os.unlink({str(folder / 'queue.json')!r}); sys.exit(1)"
    command = [sys.executable, "-c", lose]
    assert main(["run", f"--folder={folder}", "--source=dish", "--", *command]) == 1
    assert "the slot was lost during the round" in capsys.readouterr().err


def test_a_command_that_does_not_exist(folder, capsys):
    assert main(["run", f"--folder={folder}", "--source=dish", "--", "no-such-program"]) == 127
    assert "no-such-program" in capsys.readouterr().err
    assert names(folder) == []


@pytest.mark.parametrize(
    "wrong",
    [
        ["run", "--source=dish", "--", "true"],
        ["run", "--folder=x", "--", "true"],
        ["run", "--folder=x", "--source=dish"],
        ["run", "--folder=x", "--source=two words", "--", "true"],
        ["run", "--folder=x", "--source=dish", "--minutes=0", "--", "true"],
    ],
)
def test_mistakes(wrong, capsys):
    with pytest.raises(SystemExit) as error:
        main(wrong)
    assert error.value.code == 2
    assert "usage:" in capsys.readouterr().err


def test_the_list(folder, clock, capsys):
    assert main(["list", f"--folder={folder}"]) == 0
    assert capsys.readouterr().out == "nobody\n"
    assert not folder.exists()

    with Queue(folder).slot("dish", "docker:shared", name="nightly"):
        Queue(folder).slot("dish", name="mine", priority="high").ask()
        Queue(folder).slot("receiver", name="other").ask()
        main(["list", f"--folder={folder}"])
        assert [line.split() for line in capsys.readouterr().out.splitlines()] == [
            ["1", "runs", "normal", "dish,docker:shared", "nightly", "until", "08:15", "UTC"],
            ["2", "waits", "high", "dish", "mine", "for", "nightly"],
            ["3", "next", "normal", "receiver", "other"],
        ]
        main(["list", f"--folder={folder}", "--json"])
        first, second, third = json.loads(capsys.readouterr().out)
        assert first == {
            "number": 1,
            "name": "nightly",
            "state": "runs",
            "priority": "normal",
            "sources": {"dish": False, "docker": True},
            "asked": int(clock()),
            "begin": int(clock()),
            "end": int(clock()) + 900,
            "waits_for": [],
        }
        assert (second["state"], second["waits_for"]) == ("waits", [1])
        assert (second["begin"], second["end"]) == (None, None)
        assert (third["state"], third["waits_for"]) == ("next", [])


def test_as_a_module(folder):
    command = [sys.executable, "-m", "dvb_testfarm.queue", "list", f"--folder={folder}"]
    done = subprocess.run(command, capture_output=True, text=True)
    assert (done.returncode, done.stdout, done.stderr) == (0, "nobody\n", "")


def test_a_list_that_cannot_be_read(folder, capsys):
    folder.mkdir()
    (folder / "queue.json").write_text("{")
    assert main(["list", f"--folder={folder}"]) == NO_RESULT
    assert "cannot be read" in capsys.readouterr().err


# In pytest


FIXTURE = """
import pytest
from dvb_testfarm.queue import Queue

@pytest.fixture(scope="session")
def dish():
    with Queue({folder!r}).slot("dish", name="b") as slot:
        yield slot

def test_with_the_dish(dish):
    pass
"""


def test_a_test_without_a_slot_has_no_result(pytester, folder):
    pytester.makepyfile(FIXTURE.format(folder=str(folder)))
    pytester.runpytest().assert_outcomes(passed=1)
    with Queue(folder).slot("dish", name="nightly"):
        result = pytester.runpytest()
    result.stdout.fnmatch_lines(
        ["*: busy: dish is used by nightly until * UTC", "*1 no result in*"]
    )


# The page


def test_every_option_is_explained(capsys):
    page = (Path(__file__).resolve().parents[2] / "docs/queue.md").read_text(encoding="utf-8")
    for command in ("run", "list"):
        with pytest.raises(SystemExit):
            main([command, "--help"])
        options = {
            word.strip(",[]")
            for word in capsys.readouterr().out.split()
            if word.strip("[").startswith("--") and len(word) > 2
        }
        assert options - {"--help"}
        assert [name for name in options - {"--help"} if f"`{name}" not in page] == []
