# SPDX-License-Identifier: GPL-2.0-or-later
"""One command shows a test before and after a commit, and says if it is a proof."""

import pytest

from .conftest import AFTER, BEFORE, answer

# The pretended enigma2 knows its commit; the fault is there before the commit.
FAULT = f'dut.python("result = commit == {AFTER!r}")'
GOOD = f"""
def test_fault(dut):
    assert {FAULT}, "the fault itself"
"""


def test_proof(pc):
    result = pc.replay(GOOD)

    assert result.ret == 0
    result.stdout.fnmatch_lines(
        [
            "Replay of 2222222",
            "*before*after",
            "*::test_fault  failed at 111111111111  passed at 222222222222",
            "*::test_fault, failed before:",
            "*AssertionError: the fault itself",
            "PROVEN*",
        ]
    )
    assert pc.containers == []


PLUGIN_GOOD = f"""
def test_fault(dut):
    assert commits(dut)[1] == {AFTER!r}, "the fault itself"
def commits(dut):
    return dut.python("result = [commit, openwebif]")
"""


def test_commit_of_a_plugin(pc):
    pc.plugin_commits({"2222222^": BEFORE, "2222222": AFTER})

    result = pc.replay(
        PLUGIN_GOOD + "@control\ndef test_enigma2(dut): assert commits(dut)[0] is None\n",
        commit="openwebif.commit=2222222",
    )

    assert result.ret == 0
    result.stdout.fnmatch_lines(
        [
            "Replay of openwebif.commit=2222222",
            "*::test_fault * failed at 111111111111  passed at 222222222222",
            "*::test_enigma2 (control)  passed at 111111111111  passed at 222222222222",
            "PROVEN*",
        ]
    )


def test_commit_of_a_plugin_that_ran_another_one_is_no_proof(pc):
    pc.plugin_commits({"2222222^": BEFORE, "2222222": "3" * 40})

    result = pc.replay(
        "def test_it(dut, dut_version): assert dut_version == 'after'",
        commit="openwebif.commit=2222222",
    )

    assert result.ret == 1
    result.stdout.fnmatch_lines(["NOT PROVEN  *ran on another commit"])


def test_plugin_that_the_place_does_not_have_is_no_proof(pc):
    result = pc.replay(GOOD, commit="other.commit=2222222")

    assert result.ret == 1
    result.stdout.fnmatch_lines(
        ["*does not offer other.commit=2222222^*", "NOT PROVEN  *skipped before the commit"]
    )


def test_nothing_is_built_again(pc):
    pc.replay(GOOD)

    built = [line for line in pc.calls("build") if "--target=pc" in line]
    assert len(built) == 1
    assert "E2_COMMIT=" + "b" * 40 in built[0]


@pytest.mark.parametrize(
    ("test", "line"),
    [
        ("def test_it(dut): assert 0", "still fails after the commit"),
        ("def test_it(dut): pass", "does not notice the commit"),
        (f"def test_it(dut): assert not {FAULT}", "still fails after the commit"),
        (
            f"def test_it(dut):\n    if not {FAULT}: pytest.skip('not here')",
            "proves nothing: skipped before the commit",
        ),
        (
            f"def test_it(dut):\n    if {FAULT}: pytest.skip('not here')\n    assert 0",
            "proves nothing: skipped after the commit",
        ),
        (
            f"@control\ndef test_control(dut): assert {FAULT}\n{GOOD}",
            "the control fails before the commit",
        ),
        ("@control\ndef test_control(dut): pass", "no test here can prove something*"),
        ("def test_it(): assert 0", "no test here can prove something*"),
        (
            GOOD + "@pytest.mark.dut('tuners>=2')\ndef test_it(dut): pass",
            "proves nothing: skipped before the commit",
        ),
    ],
)
def test_no_proof(pc, test, line):
    result = pc.replay(test)

    assert result.ret == 1
    result.stdout.fnmatch_lines([f"NOT PROVEN  *{line}"])
    result.stdout.no_fnmatch_line("PROVEN*")


def test_control(pc):
    result = pc.replay(GOOD + "@control\ndef test_ordinary(dut): pass\n")

    assert result.ret == 0
    result.stdout.fnmatch_lines(
        ["*::test_ordinary (control)  passed at 111111111111  passed at 222222222222"]
    )


def test_commit_that_needs_a_build_is_no_proof(pc):
    pc.commits(
        {"2222222^": answer(BEFORE), "2222222": answer(AFTER, needs_build=["lib/base/a.cpp"])}
    )

    result = pc.replay(GOOD)

    assert result.ret == 1
    result.stdout.fnmatch_lines(
        [
            "*failed at 111111111111  no result at unknown",
            "*need a new build: lib/base/a.cpp*",
            "NOT PROVEN  *proves nothing: no result after the commit",
        ]
    )


def test_no_result_before_is_no_proof(pc):
    pc.commits({"2222222^": answer(BEFORE, needs_build=["configure.ac"]), "2222222": answer(AFTER)})

    result = pc.replay(GOOD)

    assert result.ret == 1
    result.stdout.fnmatch_lines(["NOT PROVEN  *proves nothing: no result before the commit"])


def test_same_or_another_commit_is_no_proof(pc):
    pc.commits({"2222222^": answer(AFTER), "2222222": answer(AFTER)})
    result = pc.replay("def test_it(dut, dut_version): assert dut_version == 'after'")
    assert result.ret == 1
    result.stdout.fnmatch_lines(["*both ran on the same commit"])

    pc.commits({"2222222^": answer(BEFORE), "2222222": answer("3" * 40)})
    result = pc.replay("def test_it(dut, dut_version): assert dut_version == 'after'")
    assert result.ret == 1
    result.stdout.fnmatch_lines(["*ran on another commit"])


def test_parameters_and_classes(pc):
    result = pc.replay(
        f"""
class TestSkin:
    @pytest.mark.parametrize("skin", ["one", "before-two"])
    def test_it(self, dut, skin): assert {FAULT}
"""
    )

    assert result.ret == 0
    result.stdout.fnmatch_lines(
        ["*::TestSkin::test_it[[]one] *failed*passed*", "*test_it[[]before-two] *failed*passed*"]
    )


def test_options_go_to_pytest(pc):
    result = pc.replay(GOOD + "def test_other(dut): assert 0\n", "-k", "fault", "-q")
    assert result.ret == 0

    result = pc.replay(GOOD, "-k", "nothing")
    assert result.ret == pytest.ExitCode.NO_TESTS_COLLECTED


def test_stopping_halfway_is_no_proof(pc):
    result = pc.replay(GOOD, "-x")

    assert result.ret != 0
    result.stdout.no_fnmatch_line("PROVEN*")


@pytest.mark.parametrize(
    "commit", ["main", "openwebif.commit=main", "openwebif=2222222", ".commit=2222222"]
)
def test_mistakes_on_the_command_line(pc, commit):
    result = pc.replay(GOOD, commit=commit)

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([f"not the hash of a commit: {commit}"])
    assert pc.journal == []
