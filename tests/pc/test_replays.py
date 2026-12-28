# SPDX-License-Identifier: GPL-2.0-or-later
"""Many replays with one command, and a table at the end."""

import os
import signal
import subprocess
import sys

import pytest

from dvb_testfarm import replays
from dvb_testfarm.wait import wait_until

from .test_replay import FAULT


def test_the_file():
    text = "# a remark\n\n102bb5737b 'a test.py' -k x  # more\na=1..2 b.py\n"
    assert replays.read(text) == [["102bb5737b", "a test.py", "-k", "x"], ["a=1..2", "b.py"]]
    for wrong, message in (
        ("", "no replay"),
        ("# only this", "no replay"),
        ("\n102bb5737b", "line 2: name a test"),
        ("a 'b", "line 1: No closing quotation"),
    ):
        with pytest.raises(ValueError, match=message):
            replays.read(wrong)


def test_the_table():
    found = replays.table([["a", "x y.py"], ["b", "z.py"], ["c", "z.py"]], [(0, 9.6), (3, 120)])

    assert found.splitlines() == [
        "PROVEN          10 s  a 'x y.py'",
        "NO ANSWER (3)  120 s  b z.py",
        "NOT RUN               c z.py",
        "",
        "1 of 3 proven",
    ]


@pytest.fixture
def project(pc):
    pc.path.joinpath("test_good.py").write_text(f"def test_it(dut): assert {FAULT}\n")
    pc.path.joinpath("test_bad.py").write_text("def test_it(dut): pass\n")
    return pc


def run(pc, lines, *options):
    (pc.path / "all.txt").write_text(lines)
    return pc.pytester.run(sys.executable, "-m", "dvb_testfarm.replays", "all.txt", *options)


def test_one_after_the_other(project):
    result = run(project, "2222222 test_bad.py\n2222222 test_good.py\n", "--dut=pc")

    assert result.ret == 1
    result.stdout.fnmatch_lines(
        [
            "=== 1 of 2: 2222222 test_bad.py",
            "NOT PROVEN  *",
            "=== 2 of 2: 2222222 test_good.py",
            "PROVEN  fails without*",
            "=== 2 replays",
            "NOT PROVEN * s  2222222 test_bad.py",
            "PROVEN * s  2222222 test_good.py",
            "1 of 2 proven",
        ]
    )
    assert run(project, "2222222 test_good.py\n").ret == 0


def test_a_file_that_is_not_right(project):
    result = run(project, "2222222\n")
    assert result.ret == 4
    result.stderr.fnmatch_lines(["all.txt: line 1: name a test after the commit"])
    result = project.pytester.run(sys.executable, "-m", "dvb_testfarm.replays", "none.txt")
    result.stderr.fnmatch_lines(["none.txt: No such file or directory"])


def test_ctrl_c_lets_pytest_clean_up(project):
    (project.path / "test_slow.py").write_text(
        "import pathlib, time\n"
        "def test_it(dut):\n"
        "    pathlib.Path('started').touch()\n"
        "    try: time.sleep(60)\n"
        "    finally: time.sleep(1); pathlib.Path('cleaned').touch()\n"
    )
    (project.path / "all.txt").write_text("2222222 test_slow.py\n2222222 test_good.py\n")
    process = subprocess.Popen(
        [sys.executable, "-m", "dvb_testfarm.replays", "all.txt"],
        cwd=project.path,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    wait_until((project.path / "started").exists, 60, "the test", interval=0.05)
    os.killpg(process.pid, signal.SIGINT)
    output = process.communicate(timeout=60)[0]

    assert process.returncode == 1, output
    assert (project.path / "cleaned").exists()
    assert "\nSTOPPED " in output and "\nNOT RUN " in output
    assert project.containers == []
