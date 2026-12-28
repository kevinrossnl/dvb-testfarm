# SPDX-License-Identifier: GPL-2.0-or-later
"""The version in which a fault began or disappeared is found, or the search says why not."""

import subprocess
import sys
from pathlib import Path

import pytest

from dvb_testfarm.search import FAILED, PASSED, UNKNOWN, furthest, narrow

ROOT = Path(__file__).resolve().parents[2]

# The search itself, without pytest


@pytest.mark.parametrize("count", [2, 3, 4, 17, 100])
def test_every_place_is_found(count):
    for change in range(1, count):
        asked = []

        def ask(number, change=change, asked=asked):
            asked.append(number)
            return PASSED if number < change else FAILED

        assert narrow(PASSED, FAILED, count, ask) == (change - 1, change)
        assert len(asked) <= (count - 1).bit_length()


def test_versions_without_a_result_are_left_out():
    broken = range(30, 60)

    def ask(number):
        if number in broken:
            return UNKNOWN
        return FAILED if number < 70 else PASSED

    assert narrow(FAILED, PASSED, 100, ask) == (69, 70)


def test_a_change_between_versions_without_a_result():
    asked = []

    def ask(number):
        asked.append(number)
        if 4 <= number <= 6:
            return UNKNOWN
        return FAILED if number < 5 else PASSED

    assert narrow(FAILED, PASSED, 10, ask) == (3, 7)
    assert len(asked) == len(set(asked))  # nothing is tested twice


def test_away_from_what_did_not_work():
    assert furthest(0, 16, set()) == 8
    assert furthest(0, 16, {8}) in (4, 12)
    assert furthest(0, 2, {1}) is None


# With pytest

FAULT = """
def test_it(dut):
    version = int(dut.python("result = commit")[:2])
    assert {}, f"the fault itself, in {{version}}"
"""


def test_where_a_fault_disappeared(versions):
    versions.history(10)

    result = versions.search(FAULT.format("version >= 7"))

    assert result.ret == 0
    result.stdout.fnmatch_lines(
        [
            "FOUND  The fault disappeared in",
            "  070707070707  2026-12-01  Title 7",
            "The version before it is",
            "  060606060606  2026-12-01  Title 6",
            "failed     000000000000  2026-12-01  Title 0",
            "*AssertionError: the fault itself, in 0",
            "failed     060606060606 *",
            "passed     070707070707 *",
            "passed     090909090909 *",
        ]
    )
    assert len([line for line in result.outlines if line.startswith("Testing")]) <= 6
    assert versions.containers == []


def test_where_a_fault_began(versions):
    versions.history(4)

    result = versions.search(FAULT.format("version < 1"))

    assert result.ret == 0
    result.stdout.fnmatch_lines(["FOUND  The fault began in", "  010101010101 *"])


def test_a_version_that_does_not_build(versions):
    versions.history(5, needs_build=[2])
    versions.broken(**{versions.commit(2): "a.cpp:1: error: no such thing"})

    result = versions.search(FAULT.format("version >= 2"))

    assert result.ret == 0
    result.stdout.fnmatch_lines(
        [
            "FOUND  The fault disappeared after",
            "  010101010101 *",
            "and not later than",
            "  030303030303 *",
            "Of 1 between them there is no result.",
            "no result  020202020202 *",
            "*does not build*",
        ]
    )


CONTROL = """
@control
def test_control(dut):
    assert dut.python("result = commit")[:2] != "02", "something else is broken"
"""


def test_a_version_in_which_the_control_fails(versions):
    versions.history(5)

    result = versions.search(FAULT.format("version >= 4") + CONTROL)

    assert result.ret == 0
    result.stdout.fnmatch_lines(
        ["  040404040404 *", "no result  020202020202 *", "*the control fails: *something else*"]
    )


@pytest.mark.parametrize(
    ("condition", "message"),
    [("True", "both ends passed*"), ("False", "both ends failed*")],
)
def test_nothing_to_search_for(versions, condition, message):
    versions.history(5)

    result = versions.search(FAULT.format(condition))

    assert result.ret == 1
    result.stdout.fnmatch_lines([f"NOT FOUND  {message}"])
    result.stdout.no_fnmatch_line("FOUND*")


def test_no_result_at_an_end(versions):
    versions.history(3, needs_build=[2])
    versions.settings(build=False)

    result = versions.search(FAULT.format("version >= 1"))

    assert result.ret == 1
    result.stdout.fnmatch_lines(["NOT FOUND  the search needs a result at both ends"])


def test_not_on_one_line(versions):
    versions.history(3)
    (versions.home / "history.json").write_text("[]")

    result = versions.search(FAULT.format("True"))

    assert result.ret == 1
    result.stdout.fnmatch_lines(["NOT FOUND  0000000 is not a version before 0202020*"])


def test_only_a_control_finds_nothing(versions):
    versions.history(3)

    result = versions.search(CONTROL)

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stdout.fnmatch_lines(["no test here can find something*"])


@pytest.mark.parametrize("span", ["1111111", "main..1111111", "1111111...2222222"])
def test_mistakes_on_the_command_line(versions, span):
    versions.history(3)

    result = versions.search(FAULT, span=span)

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    assert versions.journal == []


def test_a_kept_build_is_used_again(versions):
    """The place offers what it has built before to the script that chooses a build."""
    versions.history(3, needs_build=[0, 1])

    versions.search(FAULT.format("version >= 1"))

    chosen = [line for line in versions.calls("build") if "--target=version " in line]
    assert versions.commit(0) not in chosen[0].partition("BASES=")[2]
    assert versions.commit(0) in chosen[1].partition("BASES=")[2]


# The list of versions, from a real repository


@pytest.fixture
def repository(tmp_path):
    folder = tmp_path / "source"

    def git(*words):
        settings = ["-c", "user.name=x", "-c", "user.email=x@example.com", "-c"]
        command = ["git", "-C", str(folder), *settings, "commit.gpgsign=false", *words]
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()

    folder.mkdir()
    git("init", "--quiet", "--initial-branch=main")
    for title in ("one", "two"):
        git("commit", "--quiet", "--allow-empty", "-m", title)
    git("checkout", "--quiet", "-b", "side")
    git("commit", "--quiet", "--allow-empty", "-m", "aside")
    git("checkout", "--quiet", "main")
    git("commit", "--quiet", "--allow-empty", "-m", "three")
    git("merge", "--quiet", "--no-ff", "-m", "merge", "side")
    git("remote", "add", "origin", str(folder))
    return git


def listed(git, old, new):
    folder = git("rev-parse", "--show-toplevel")
    code = (
        "import sys; sys.path[:0] = sys.argv[1:3]; from versions import *;"
        "print(*(title for _, _, title in versions(Repository(sys.argv[3]), *sys.argv[4:])))"
    )
    folders = [str(ROOT / "docker/pc"), str(ROOT / "docker/build")]
    commits = [git("rev-parse", old), git("rev-parse", new)]
    done = subprocess.run(
        [sys.executable, "-B", "-c", code, *folders, folder, *commits],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.split()


def test_the_main_line(repository):
    assert listed(repository, "main~3", "main") == ["one", "two", "three", "merge"]
    assert listed(repository, "main~1", "main") == ["three", "merge"]


def test_a_commit_that_is_not_on_the_main_line(repository):
    assert listed(repository, "side", "main") == []
    assert listed(repository, "main", "main~2") == []
