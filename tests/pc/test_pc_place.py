# SPDX-License-Identifier: GPL-2.0-or-later
"""The place `pc`, with a docker that only pretends."""

import os
import signal
import subprocess
import sys
import time

import pytest

from .conftest import AFTER, BUILD, answer

COMMIT = "@pytest.mark.dut('enigma2.commit=2222222')\n"


def test_a_clean_container_for_every_test(pc):
    result = pc.run(
        """
@pytest.mark.parametrize("number", [1, 2])
@pytest.mark.dut(impact="reversible")
def test_it(dut, number):
    with pytest.raises(FileNotFoundError):
        dut.read("mark")
    dut.write("mark", b"\\x00\\xff")
    assert dut.read("mark") == b"\\x00\\xff"
""",
        "--dut-impact=reversible",
    )
    result.assert_outcomes(skipped=2)  # devices.yaml allows safe tests only

    settings = {"builds": [BUILD], "name": "example"}
    pc.devices(pc={"kind": "pc", "impact": "reversible", "settings": settings})
    pc.pytester.runpytest_subprocess("--dut-impact=reversible").assert_outcomes(passed=2)

    assert len(pc.calls("create")) == 2
    assert len(pc.calls("rm")) == 2
    assert pc.containers == []


def test_how_a_container_starts(pc):
    pc.settings(cpus=3)
    pc.run("def test_it(dut): pass\n").assert_outcomes(passed=1)

    (create,) = pc.calls("create")
    words = create.split()
    for option in (
        "--rm",
        "--network=none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--cpus=3",
        "--memory=3g",
        "--memory-swap=3g",  # the same, so no swap
    ):
        assert option in words
    for word in ("--privileged", "--publish", "-p", "--volume", "-v", "--mount", "--device"):
        assert not any(found.partition("=")[0] == word for found in words)
    assert any(word.startswith("--name=example-") for word in words)
    assert "JOBS=3" in " ".join(pc.calls("build"))


@pytest.mark.parametrize("stopped", [0, 1])
def test_a_program_that_takes_too_much_memory(pc, stopped):
    """The kernel stops it without a word, so the log has to say it."""
    (pc.home / "memory.json").write_text(str(stopped))
    pc.run(
        """
def test_log(dut):
    assert ("took more than 3g of memory" in dut.logs()["enigma2"]) is STOPPED
""".replace("STOPPED", str(bool(stopped)))
    ).assert_outcomes(passed=1)


def test_docker_must_use_buildkit(pc):
    """Without the part buildx, docker falls back to a builder that cannot read our recipe. Its
    message is about something else. With this variable docker says what is missing."""
    pc.run("def test_it(dut): pass\n").assert_outcomes(passed=1)

    assert (pc.home / "buildkit.txt").read_text() == "1"


def test_run(pc):
    pc.run(
        """
def test_it(dut):
    result = dut.run(["sh", "-c", "echo out; echo err >&2; exit 3"])
    assert (result.code, result.stdout, result.stderr) == (3, "out\\n", "err\\n")
    assert dut.run(["echo", "$HOME", "a b"]).stdout == "$HOME a b\\n"
    assert dut.run(["cat"]).stdout == ""
    assert dut.run(["no-such-command"]).code == 127
    with pytest.raises(TimeoutError, match="sleep took more than 0.5 s"):
        dut.run(["sleep", "30"], timeout=0.5)
"""
    ).assert_outcomes(passed=1)


def test_file_that_cannot_be_written(pc):
    pc.run(
        """
def test_it(dut):
    with pytest.raises(FileNotFoundError):
        dut.write("no/such/folder", b"")
    with pytest.raises(OSError):
        dut.read(".")
"""
    ).assert_outcomes(passed=1)


def test_commit_of_the_result(pc):
    result = pc.run(
        COMMIT + "def test_commit(dut): assert 0\ndef test_build(dut): assert 0\n",
    )

    result.stdout.fnmatch_lines(
        [f"commit: {AFTER}", "*skin.py", "*po/nl.po", "a line of enigma2", f"commit: {BUILD}"]
    )
    copied = pc.calls("cp")
    assert len(copied) == 1  # the build itself needs no other files


@pytest.mark.parametrize("value", ["main", "123", "2222222;ls", "2222222^^", "2222222~x"])
def test_what_is_not_a_commit_is_not_offered(pc, value):
    result = pc.run(f"@pytest.mark.dut('enigma2.commit={value}')\ndef test_it(dut): pass\n", "-rs")

    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines([f"*does not offer enigma2.commit={value}"])
    assert pc.journal == []


def no_result(result, text):
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["*= no result =*", f"*test_it: {text}*", "*1 no result*"])


def test_commit_with_c_plus_plus(pc):
    paths = [f"lib/base/{number}.cpp" for number in range(7)]
    pc.commits({"2222222": answer(AFTER, needs_build=paths)})

    result = pc.run(COMMIT + "def test_it(dut): pass\n", "--dut-repeat=1")

    no_result(result, f"error: commit {AFTER} cannot be tested on an existing build. *")
    result.stdout.fnmatch_lines(["*need a new build: lib/base/0.cpp, *4.cpp and 2 more. *"])
    result.stdout.no_fnmatch_line("*trying again*")
    assert not any("--target=pc" in line for line in pc.calls("build"))
    assert pc.calls("create") == []


def test_two_commits(pc):
    test = "@pytest.mark.dut('enigma2.commit=3333333')\n" + COMMIT + "def test_it(dut): pass\n"

    no_result(pc.run(test), "error: the test asks for more than one commit: 2222222, 3333333")


@pytest.mark.parametrize(
    ("settings", "text"),
    [
        ({"builds": ["1234567"]}, "settings.builds: must be a list of commits*"),
        ({"builds": []}, "settings.builds: must be a list of commits*"),
        ({"cpus": 0}, "settings.cpus: must be 1 or more"),
    ],
)
def test_mistakes_in_the_settings(pc, settings, text):
    pc.settings(**settings)

    no_result(pc.run("def test_it(dut): pass\n"), f"error: {text}")
    assert pc.journal == []


@pytest.mark.parametrize("command", ["images", "build", "create", "start"])
def test_docker_that_fails(pc, command):
    pc.fail(**{command: "the reason of docker"})

    result = pc.run("def test_it(dut): pass\n")

    no_result(result, "error: *")
    result.stdout.fnmatch_lines(["*the reason of docker*"])
    assert pc.containers == []


def test_no_docker(pc, monkeypatch):
    monkeypatch.setenv("PATH", str(pc.pytester.mkdir("empty")))

    no_result(pc.run("def test_it(dut): pass\n"), "error: the command docker was not found*")


def test_container_that_stops_during_a_test(pc):
    # One byte on its input is not the end; the folder that disappears is.
    result = pc.run(
        """
def test_it(dut):
    dut._process.stdin.close()
    dut._process.wait(10)
    dut.run(["true"])
"""
    )

    no_result(result, "connection: the container is gone")


def test_python_in_enigma2(pc):
    pc.commits({"2222222": answer(AFTER)})
    result = pc.run(
        COMMIT
        + """
def test_answer(dut): assert dut.python("result = [1, None, 'x']") == [1, None, "x"]
"""
        + COMMIT
        + """
def test_error(dut): dut.python("error = 'NameError: name'")
"""
        + COMMIT
        + """
def test_crash(dut): dut.python("ended = 5")
"""
    )

    result.assert_outcomes(passed=1, failed=2)
    result.stdout.fnmatch_lines(
        ["*Enigma2Error: in enigma2:", "*NameError: name", "*enigma2 ended with exit code 5:"]
    )


def start_in_the_background(pc, test):
    pc.pytester.makepyfile(test)
    process = subprocess.Popen(
        [sys.executable, "-m", "pytest", "--dut-repeat=0"],
        cwd=pc.path,
        stdout=subprocess.DEVNULL,
        start_new_session=True,
    )
    end = time.monotonic() + 30
    while not (pc.path / "started").exists() and time.monotonic() < end:
        time.sleep(0.05)
    assert pc.containers
    return process


WAIT = """
import pathlib, time
def test_it(dut):
    pathlib.Path("started").touch()
    COMMAND
"""


@pytest.mark.parametrize("command", ["time.sleep(60)", "dut.run(['sleep', '60'], timeout=60)"])
def test_ctrl_c(pc, command):
    process = start_in_the_background(pc, WAIT.replace("COMMAND", command))
    time.sleep(0.5)

    os.killpg(process.pid, signal.SIGINT)  # like a terminal does: to the whole group

    assert process.wait(30) == pytest.ExitCode.INTERRUPTED
    assert pc.containers == []


def test_killed(pc):
    process = start_in_the_background(pc, WAIT.replace("COMMAND", "time.sleep(60)"))

    process.kill()
    process.wait(10)

    end = time.monotonic() + 10
    while pc.containers and time.monotonic() < end:
        time.sleep(0.05)
    assert pc.containers == []


def test_what_release_missed_goes_at_the_end(pc):
    result = pc.run(
        """
def test_it(dut):
    dut.release = lambda: None
"""
    )

    result.assert_outcomes(passed=1)
    assert pc.containers == []


def test_a_build_that_fails_is_tried_once(pc):
    """It takes minutes, and the next test asks for the same build."""
    pc.fail(build="the reason of docker")

    result = pc.run("def test_one(dut): pass\ndef test_two(dut): pass\n", "--dut-repeat=2")

    assert len(pc.calls("build")) == 1
    result.stdout.fnmatch_lines(["*test_two: the same as *test_one"])


def test_a_build_is_announced(pc):
    """Otherwise pytest shows nothing for minutes, and it looks as if it hangs."""
    pc.fail(build="the reason of docker")
    result = pc.run("def test_it(dut): pass\n")
    # The build failed, so this was told before it, not after it.
    result.stdout.fnmatch_lines([f"pc: building enigma2 {BUILD[:12]}; this takes minutes, *once"])

    pc.fail()
    result = pc.run("def test_it(dut): pass\n")
    result.stdout.fnmatch_lines(["pc: building enigma2 *", "pc: enigma2 is built"])
    result = pc.run("def test_it(dut): pass\n")
    result.stdout.no_fnmatch_line("pc: *")  # there is an image now


def test_the_first_download_is_announced(pc):
    pc.run(COMMIT + "def test_it(dut): pass\n").stdout.fnmatch_lines(
        ["pc: comparing commit 2222222 with the builds; the first time *", "pc: building enigma2 *"]
    )
    pc.run(COMMIT + "def test_it(dut): pass\n").stdout.no_fnmatch_line("pc: *")


def test_restart(pc):
    """It asks enigma2 to stop, and only starts it when it has stopped."""
    pc.run(
        """
@pytest.mark.dut("enigma2.restart")
def test_it(dut):
    calls = []
    dut.start_enigma2 = lambda: calls.append(dut._has_ended()) or dut.run(
        ["rm", "opt/dvb-testfarm/ended"]
    )
    dut.restart()
    assert calls == [True] and not dut._has_ended()
    dut.write("opt/dvb-testfarm/ended", b"139")  # after a crash there is nothing to stop
    dut.restart()
    assert calls == [True, True]
"""
    ).assert_outcomes(passed=1)
