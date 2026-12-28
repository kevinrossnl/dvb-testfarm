# SPDX-License-Identifier: GPL-2.0-or-later
"""A round that is about the same as one that passed does not run again."""

import subprocess
import sys

import pytest

PASSES = "def test_it(dut): pass\n"
SKIPPED = "*nothing changed since the round of 20* UTC, which passed*"


@pytest.fixture
def project(farm, tmp_path_factory):
    farm.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))
    (farm.path / ".gitignore").write_text("*\n!test_*.py\n!devices.yaml\n!.gitignore\n")
    # Only a place that says what it tests can be compared.
    (farm.path / "conftest.py").write_text(
        "import os\n"
        "from fake_place import FakePlace\n"
        "FakePlace.identity = lambda place: os.environ.get('IDENTITY')\n"
    )
    farm.setenv("IDENTITY", "one")
    farm.device("one")

    def git(*command):
        identity = ["-c", "user.name=nobody", "-c", "user.email=nobody@example.com"]
        subprocess.run(["git", *identity, *command], cwd=farm.path, check=True)

    def commit(test=PASSES):
        farm.pytester.makepyfile("import pytest\n" + test)
        git("add", ".")
        git("-c", "commit.gpgsign=false", "commit", "--quiet", "--allow-empty", "--message=change")

    git("init", "--quiet")
    commit()
    farm.commit = commit
    # Not runpytest_subprocess: that adds an option that is another one every time.
    farm.round = lambda *options: farm.pytester.run(
        sys.executable, "-m", "pytest", "--dut-if-changed", *options
    )
    return farm


def ran(result):
    """Tell whether the round ran; if not, it must be a success that says why."""
    if "1 passed" in result.stdout.str():
        return True
    assert result.ret == 0
    result.stdout.fnmatch_lines([SKIPPED])
    return False


def test_only_the_first_time(project):
    assert [ran(project.round()) for _ in range(3)] == [True, False, False]
    assert ran(project.pytester.run(sys.executable, "-m", "pytest"))  # without the option


def test_what_counts_as_a_change(project):
    assert ran(project.round())
    project.setenv("IDENTITY", "another plugin")
    assert ran(project.round())
    project.device("one", labels=["other"])
    project.commit()
    assert ran(project.round())
    assert ran(project.round("--dut-repeat=0"))
    assert not ran(project.round("--dut-repeat=0"))
    assert not ran(project.round())


def test_a_round_that_failed_runs_again(project):
    project.commit("def test_it(dut): assert 0\n")

    for _ in range(2):
        project.round().assert_outcomes(failed=1)


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (
            lambda project: project.pytester.makepyfile(PASSES + "# more\n"),
            "there are changes that are not in git",
        ),
        (
            lambda project: (project.path / "conftest.py").unlink(),
            "one can have changed by itself",
        ),
        (
            lambda project: project.commit("def test_it(): pass\n"),
            "no test uses a device",
        ),
    ],
)
def test_when_it_does_not_know(project, change, why):
    assert ran(project.round())
    change(project)

    results = [project.round() for _ in range(2)]

    assert all(map(ran, results))
    results[1].stdout.fnmatch_lines([f"*--dut-if-changed: this round runs: {why}"])


def test_a_change_that_is_not_published(project):
    """The file with the diff is not in git, or not in this repository."""
    wanted = "2222222+../fix.diff"
    project.device("one", properties={"enigma2.commit": wanted})
    project.commit(f'@pytest.mark.dut("enigma2.commit={wanted}")\n{PASSES}')

    results = [project.round() for _ in range(2)]

    assert all(map(ran, results))
    results[1].stdout.fnmatch_lines(["*this round runs: a test uses a change that is not*"])


def test_the_pc_says_what_it_tests(tmp_path):
    from dvb_testfarm.config import Device
    from dvb_testfarm.places.pc import PcPlace

    (tmp_path / "plugin.py").write_text("one")
    settings = {"plugin": str(tmp_path), "plugin_at": "Extensions/Example"}

    def identity():
        return PcPlace(Device("pc", "pc", settings=settings)).identity()

    first = identity()
    assert identity() == first
    (tmp_path / "plugin.py").write_text("two")
    assert identity() != first
