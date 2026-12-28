# SPDX-License-Identifier: GPL-2.0-or-later
"""Building a commit and keeping it, with a docker that only pretends."""

import json
import os
import subprocess
import sys

import pytest

from dvb_testfarm.build import COMPILE, OUT_OF_MEMORY, Store, memory_for, why
from dvb_testfarm.own_change import fingerprint
from dvb_testfarm.places.pc import MEMORY_EVENTS

ONE = """
@pytest.mark.dut("enigma2.commit=2222222")
def test_one(dut):
    assert dut.python("result = built") == "{commit} sdl"
"""


def test_commit_is_built_once(pc):
    test = ONE.format(commit=pc.AFTER) + ONE.format(commit=pc.AFTER).replace("_one", "_two")

    pc.run(test).assert_outcomes(passed=2)
    assert len(pc.calls("run")) == 1

    pc.run(test).assert_outcomes(passed=2)  # and another run of pytest
    assert len(pc.calls("run")) == 1
    assert len(pc.builds) == 1
    assert pc.containers == []


def test_not_without_the_setting(pc):
    pc.settings()

    result = pc.run(ONE)

    result.stdout.fnmatch_lines(["*files differ that need a new build: lib/gdi/epng.cpp*"])
    assert pc.calls("run") == []


def test_how_it_is_built(pc):
    pc.settings(build=True, cpus=3)
    pc.run(ONE.format(commit=pc.AFTER)).assert_outcomes(passed=1)

    (words,) = [line.split() for line in pc.calls("run")]
    for option in ("--rm", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--cpus=3"):
        assert option in words
    assert words[-3:] == [pc.AFTER, "sdl", "3"]
    assert any(word.startswith("--label=dvb-testfarm.run=") for word in words)
    # The recipe of the build comes in through a pipe, not from a folder we do not own.
    assert all("--file=-" in line for line in pc.calls("build"))


def test_a_build_has_a_limit_for_its_memory(pc, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(os, "sysconf", {"SC_PAGE_SIZE": 2**30, "SC_PHYS_PAGES": 40}.get)
        assert [memory_for(jobs) for jobs in (1, 3, 15, 24)] == [4, 6, 30, 30]

    pc.settings(build=True, cpus=1)
    pc.broken(**{pc.AFTER: f"cc1plus: error: Killed\n{OUT_OF_MEMORY}\n"})
    result = pc.run(ONE)

    (command,) = pc.calls("run")
    assert "--memory=4g --memory-swap=4g" in command
    result.stdout.fnmatch_lines(["*it took more than the 4 GB of memory*settings.cpus*"])


@pytest.mark.parametrize("stopped", [0, 2])
def test_what_the_build_says_about_memory(tmp_path, stopped):
    """The real script, with another place for the numbers of the kernel."""
    (tmp_path / "events").write_text(f"oom 1\noom_kill {stopped}\noom_group_kill 0\n")
    (tmp_path / "compile.sh").write_text('echo "$@"; exit 3\n')
    script = COMPILE.replace(MEMORY_EVENTS, str(tmp_path / "events"))

    command = ["bash", "-c", script, tmp_path / "compile.sh", "a", "b"]
    done = subprocess.run(command, capture_output=True)

    assert (done.returncode, done.stdout) == (3, b"a b\n")
    assert (OUT_OF_MEMORY.encode() in done.stderr) == bool(stopped)


def test_replay_builds_both_versions(pc):
    result = pc.replay(
        f"""
def test_it(dut):
    assert dut.python("result = built") == "{pc.AFTER} sdl"
"""
    )

    result.stdout.fnmatch_lines(["*failed at 111111111111*passed at 222222222222*", "PROVEN*"])
    assert result.ret == 0
    assert [line.split()[-3] for line in pc.calls("run")] == [pc.BEFORE, pc.AFTER]


def test_commit_that_does_not_build(pc):
    """That is no result, for every test, but it is tried only once in a run."""
    pc.broken(**{pc.AFTER: "checking for gcc -Wno-error... yes\nepng.cpp:7: error: no such type\n"})
    test = ONE + ONE.replace("_one", "_two")

    result = pc.run(test)

    result.assert_outcomes()  # neither failed nor an error of pytest
    result.stdout.fnmatch_lines(
        [
            f"*error: openatv {pc.AFTER} (sdl) does not build*",
            "*epng.cpp:7: error: no such type*",
            "*2 no result*",
        ]
    )
    result.stdout.no_fnmatch_line("*FAILED*")
    result.stdout.no_fnmatch_line("*-Wno-error*")
    assert len(pc.calls("run")) == 1
    assert pc.builds == []
    (log,) = pc.folder.glob("*.log")
    assert "-Wno-error" in log.read_text()  # the whole log is there


def test_replay_of_a_commit_that_does_not_build(pc):
    pc.broken(**{pc.BEFORE: "error: no"})

    result = pc.replay("def test_it(dut): pass\n")

    result.stdout.fnmatch_lines(["NOT PROVEN*proves nothing: no result before the commit"])
    assert result.ret == 1


def test_two_runs_at_once_build_once(pc):
    (pc.home / "slow.txt").write_text("1")
    pc.pytester.makepyfile("import pytest\n" + ONE.format(commit=pc.AFTER))
    command = [sys.executable, "-m", "pytest", "--dut-repeat=0", "-p", "no:cacheprovider"]

    runs = [
        subprocess.Popen(command, cwd=pc.path, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(2)
    ]
    outputs = [run.communicate(timeout=120)[0].decode() for run in runs]

    assert [run.returncode for run in runs] == [0, 0], "\n".join(outputs)
    assert len(pc.calls("run")) == 1


def test_limit(pc):
    """The build that was just made stays, also when it is too large by itself."""
    pc.settings(build=True, kept_gb=0)
    result = pc.replay("def test_it(dut): dut.python('result = built')\n")

    assert len(pc.calls("run")) == 2
    assert [name.split("-")[2] for name in pc.builds] == [pc.AFTER]
    result.stdout.fnmatch_lines(["*passed at 111111111111*passed at 222222222222*"])


@pytest.mark.parametrize(
    "settings, message",
    [
        ({"variant": "other"}, "settings.variant: must be one of openatv, openpli, openvix"),
        (
            {"variant": "openpli", "drawing": "egl"},
            "settings.drawing: must be one of sdl, framebuffer for openpli",
        ),
        ({"kept_gb": -1}, "settings.kept_gb: must be 0 or more"),
    ],
)
def test_wrong_settings(pc, settings, message):
    pc.settings(**settings)

    pc.run("def test_it(dut): pass\n").stdout.fnmatch_lines([f"*{message}*"])
    assert pc.journal == []


def test_variant_and_way_of_drawing(pc):
    """These are builds of their own, and a test can ask for them."""
    builds = {"kind": "pc", "settings": {"name": "example"}}
    pc.devices(
        atv=builds,
        vix={"kind": "pc", "settings": {"name": "example", "variant": "openvix"}},
        egl={
            "kind": "pc",
            "settings": {"name": "example", "variant": "openvix", "drawing": "egl"},
        },
    )

    pc.run(
        """
@pytest.mark.dut("enigma2.variant=openvix", "enigma2.python")
def test_vix(dut):
    assert dut.device.name == "vix"
    assert dut.python("result = built.split()[1]") == "sdl"

@pytest.mark.dut("enigma2.variant=openvix", "enigma2.drawing=egl")
def test_it_builds(dut):
    assert dut.device.name == "egl"

@pytest.mark.dut("enigma2.drawing=egl", "enigma2.python")
def test_it_does_not_start(dut): pass
"""
    ).assert_outcomes(passed=2, skipped=1)

    assert [name.rsplit("-", 2)[0] for name in pc.builds] == ["openvix-egl", "openvix-sdl"]


# The folder with builds


def add(folder, name, size, age):
    path = folder / name
    path.write_bytes(b"x" * size)
    os.utime(path, (1_000_000 - age, 1_000_000 - age))


def test_oldest_builds_go_first(tmp_path):
    for age, name in enumerate(["new", "used", "old", "oldest"]):
        add(tmp_path, name, 100, age)
    store = Store(tmp_path, 250)

    store.tidy("new")

    assert {path.name for path in tmp_path.iterdir()} == {"new", "used"}


def test_using_a_build_makes_it_new(tmp_path):
    add(tmp_path, "a", 100, 1)
    add(tmp_path, "b", 100, 2)
    store = Store(tmp_path, 250)
    store.open("b").close()
    add(tmp_path, "c", 100, 0)

    store.tidy("c")

    assert {path.name for path in tmp_path.iterdir()} == {"b", "c"}


def test_what_a_killed_run_left(tmp_path):
    add(tmp_path, "half.part", 100, 0)
    add(tmp_path, "lock", 0, 0)

    Store(tmp_path, 1000).tidy("new")

    assert [path.name for path in tmp_path.iterdir()] == ["lock"]


def test_build_in_use_survives(tmp_path):
    add(tmp_path, "a", 100, 1)
    store = Store(tmp_path, 0)
    with store.open("a") as file:
        store.tidy("new")
        assert store.open("a") is None
        assert len(file.read()) == 100


def test_why():
    many = "\n".join(f"a.cpp:{number}: error: wrong" for number in range(20))
    assert why("start\n" + many).splitlines()[0] == "a.cpp:0: error: wrong"
    assert len(why(many).splitlines()) == 8
    assert why("one\nKilled\n") == "one\nKilled"


# A change that is not published


def asks_for_a_diff(pc, number=""):
    return f"""
@pytest.mark.dut("enigma2.commit=2222222+fix.diff")
def test_diff{number}(dut):
    assert dut.python("result = built") == "{pc.AFTER} sdl " + open("fix.diff").read()
"""


def commits_with_diffs(pc, *diffs, needs=("lib/base/estring.cpp",)):
    found = json.loads((pc.home / "commits.json").read_text())
    alone = {**found["2222222"], "needs_build": list(needs)}
    pc.commits({**found, **{f"2222222+{diff}": alone for diff in diffs}})


def test_another_diff_is_another_build(pc):
    big = "a line of a large diff\n" * 10_000  # more than fits in a pipe
    commits_with_diffs(pc, "one", big)

    for diff in ("one", big, "one"):
        (pc.path / "fix.diff").write_text(diff)
        pc.run(asks_for_a_diff(pc)).assert_outcomes(passed=1)

    assert len(pc.calls("run")) == 2
    prints = {f"{pc.AFTER}+{fingerprint(diff.encode())}" for diff in ("one", big)}
    assert {name.split("-")[2] for name in pc.builds} == prints


def test_a_build_with_a_diff_is_not_used_for_a_commit(pc):
    commits_with_diffs(pc, "one")
    (pc.path / "fix.diff").write_text("one")
    pc.run(asks_for_a_diff(pc)).assert_outcomes(passed=1)

    pc.run(ONE.format(commit=pc.AFTER)).assert_outcomes(passed=1)

    assert len(pc.calls("run")) == 2
    assert not any("+" in line for line in pc.calls("build") if "BASES=" in line)


def test_a_diff_with_only_python_builds_the_commit_itself(pc):
    """The version without the diff can use that build as well."""
    commits_with_diffs(pc, "one")
    found = json.loads((pc.home / "commits.json").read_text())
    alone = {**found["2222222+one"], "needs_build": [], "build": pc.AFTER}
    (pc.home / "commits.json").write_text(
        json.dumps({**found, "2222222+one": {"any": found["2222222+one"], "2222222": alone}})
    )
    (pc.path / "fix.diff").write_text("one")

    pc.run(
        '@pytest.mark.dut("enigma2.commit=2222222+fix.diff")\n'
        f'def test_it(dut): assert dut.python("result = built") == "{pc.AFTER} sdl"\n'
    ).assert_outcomes(passed=1)

    assert [name.split("-")[2] for name in pc.builds] == [pc.AFTER]


def test_a_diff_that_does_not_build(pc):
    commits_with_diffs(pc, "one")
    (pc.path / "fix.diff").write_text("one")
    pc.broken(**{pc.AFTER: "estring.cpp:7: error: expected ;\n"})

    result = pc.run(asks_for_a_diff(pc))

    result.assert_outcomes()
    name = f"{pc.AFTER}+{fingerprint(b'one')}"
    result.stdout.fnmatch_lines([f"*openatv {name} (sdl) does not build*", "*1 no result*"])
