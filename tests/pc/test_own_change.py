# SPDX-License-Identifier: GPL-2.0-or-later
"""A change that is not published: a diff on a commit, or a commit in a clone."""

import subprocess

import pytest

from dvb_testfarm import own_change
from dvb_testfarm.outcome import NoResult

from .conftest import AFTER, answer

FAULT = """
def test_fault(dut):
    assert dut.python("result = repaired"), "the fault itself"
"""


@pytest.fixture
def diff(pc):
    """A diff that repairs the fault, on a commit that has it."""
    pc.commits(
        {
            "2222222": answer(AFTER),
            "2222222+good": answer(AFTER, repaired=True),
            "2222222+bad": answer(AFTER),
        }
    )
    path = pc.path / "fix.diff"
    path.write_text("good")
    return path


def test_replay_of_a_diff(pc, diff):
    result = pc.replay(FAULT, commit="2222222+fix.diff")

    assert result.ret == 0
    name = own_change.fingerprint(b"good")
    result.stdout.fnmatch_lines(
        [
            "Replay of 2222222+fix.diff",
            f"*::test_fault  failed at 222222222222  passed at 222222222222+{name}",
            "PROVEN*",
        ]
    )


def test_a_diff_that_repairs_nothing(pc, diff):
    diff.write_text("bad")

    result = pc.replay(FAULT, commit="2222222+fix.diff")

    assert result.ret == 1
    result.stdout.fnmatch_lines(["NOT PROVEN  *still fails after the commit"])
    result.stdout.no_fnmatch_line("PROVEN*")


def test_a_diff_that_does_not_fit(pc, diff):
    why = "error: patch failed: lib/python/skin.py:10"
    pc.commits({"2222222": answer(AFTER), "2222222+good": {"commit": AFTER, "does_not_fit": why}})

    result = pc.replay(FAULT, commit="2222222+fix.diff")

    assert result.ret == 1
    result.stdout.fnmatch_lines(
        [
            f"*the diff of 2222222+fix.diff does not fit on 222222222222: {why}*",
            "NOT PROVEN  *proves nothing: no result after the commit",
        ]
    )


def test_a_diff_that_changes_while_it_is_tested(pc, diff):
    test = """
def test_it(dut, dut_version):
    if dut_version == "before":
        open("fix.diff", "w").write("bad")
        assert 0
"""

    result = pc.replay(test, commit="2222222+fix.diff")

    assert result.ret == 1
    result.stdout.fnmatch_lines(["NOT PROVEN  *ran with another diff"])


def test_a_diff_that_is_not_there(pc):
    result = pc.replay(FAULT, commit="2222222+other.diff")

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["cannot read the diff other.diff: No such file or directory"])
    assert pc.journal == []


def test_a_test_asks_for_a_diff(pc, diff):
    pc.run(
        '@pytest.mark.dut("enigma2.commit=2222222+fix.diff")'
        + FAULT
        + """
@pytest.mark.dut("enigma2.commit=2222222+empty.diff")
def test_nothing(dut): pass
""",
    ).stdout.fnmatch_lines(["*cannot read the diff empty.diff*", "*1 passed, 1 no result*"])


# A clone


@pytest.fixture
def clone(tmp_path):
    """A clone with two commits that are not published."""

    def git(*command):
        identity = ["-c", "user.name=example", "-c", "user.email=example@example.com"]
        command = ["git", "-C", str(folder), *identity, "-c", "commit.gpgsign=false", *command]
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()

    folder = tmp_path / "enigma2"
    folder.mkdir()
    git("init", "--quiet", "--initial-branch=main")
    git("remote", "add", "origin", "https://github.com/example/enigma2.git")
    git("remote", "add", "own", "https://git.example.com/enigma2.git")
    for number in range(3):
        (folder / "skin.py").write_text(f"version {number}\n")
        git("add", "skin.py")
        git("commit", "--quiet", f"--message={number}")
    git("update-ref", "refs/remotes/origin/main", "HEAD~2")
    git("update-ref", "refs/remotes/own/main", "HEAD~1")  # not on GitHub
    git.folder = folder
    return git


def test_a_commit_of_a_clone(clone):
    change = own_change.read(f"{clone.folder}@main")

    assert change.base == clone("rev-parse", "HEAD~2")
    assert change.commit == clone("rev-parse", "HEAD")
    assert b"\n-version 0\n+version 2\n" in change.diff
    assert change.name("a" * 40) == f"{'a' * 40}+{change.fingerprint}"


def test_a_commit_of_a_clone_that_is_published(clone):
    change = own_change.read(f"{clone.folder}@origin/main")

    assert change.base == change.commit == clone("rev-parse", "HEAD~2")
    assert change.name(change.base) == change.base


def test_the_files_of_a_clone_do_not_count(clone):
    (clone.folder / "skin.py").write_text("not committed\n")

    assert b"not committed" not in own_change.read(f"{clone.folder}@main").diff


def test_only_a_remote_that_is_not_on_github(clone):
    clone("remote", "remove", "origin")

    assert own_change.read(f"{clone.folder}@main").base == clone("rev-parse", "HEAD~1")


@pytest.mark.parametrize(
    ("revision", "message"),
    [("other", "git does not know other in *"), ("main", "* has no published commit before main*")],
)
def test_a_clone_that_cannot_be_used(clone, revision, message):
    if revision == "main":
        clone("remote", "remove", "origin")
        clone("remote", "remove", "own")

    with pytest.raises(NoResult) as caught:
        own_change.read(f"{clone.folder}@{revision}")

    assert pytest.LineMatcher([caught.value.detail]).fnmatch_lines([message]) is None


def test_a_folder_that_is_no_clone(tmp_path):
    with pytest.raises(NoResult, match="is not a clone of enigma2"):
        own_change.read(f"{tmp_path / 'nothing'}@main")


def test_replay_of_a_clone(pc, clone):
    """The version before the last commit has a diff as well: that one is not published either."""
    old, middle, new = (clone("rev-parse", name) for name in ("HEAD~2", "HEAD~1", "HEAD"))
    diffs = [own_change.read(f"{clone.folder}@{name}").diff.decode() for name in (middle, new)]
    pc.commits(
        {
            f"{old}+{diffs[0]}": answer(old),
            f"{old}+{diffs[1]}": answer(old, repaired=True),
            old: answer(old),
        }
    )

    result = pc.replay(FAULT, commit=f"{clone.folder}@main")

    assert result.ret == 0
    result.stdout.fnmatch_lines([f"*failed at {middle[:12]}  passed at {new[:12]}", "PROVEN*"])

    result = pc.replay(FAULT, commit=f"{clone.folder}@origin/main..main")

    assert result.ret == 0
    result.stdout.fnmatch_lines([f"*failed at {old[:12]}  passed at {new[:12]}", "PROVEN*"])


def test_what_others_may_see():
    assert own_change.short("a" * 40 + "+0123") == "aaaaaaaaaaaa+0123"
    for text, shown in (
        ("enigma2.commit=2222222+my/fix.diff", "enigma2.commit=2222222+DIFF"),
        ("2222222+my/fix.diff", "2222222+DIFF"),
        ("~/src/enigma2@main..fix", "CLONE@COMMIT"),
        ("enigma2.commit=~/src/enigma2@fix", "enigma2.commit=CLONE@COMMIT"),
        ("enigma2.commit=2222222^", "enigma2.commit=2222222^"),
        ("tuners>=2", "tuners>=2"),
    ):
        assert own_change.without_paths(text) == shown
