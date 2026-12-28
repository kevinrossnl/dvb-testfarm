# SPDX-License-Identifier: GPL-2.0-or-later
"""The real thing: enigma2 in a container. Building it once takes minutes.

These tests need Docker. They are skipped without it, and on the machines of CI,
where the build would be made again every time.
"""

import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from dvb_testfarm.places import pc
from dvb_testfarm.wait import wait_until

ROOT = Path(__file__).resolve().parents[2]


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")

BUILD = "2801f1a328af7bc9b431dab30a2058bc0e41bc4b"
NAME = os.environ.get("DVB_TESTFARM_NAME", "dvb-testfarm-pc")
DEVICES = f"""
devices:
  pc:
    kind: pc
    impact: reversible
    settings: {{name: {NAME}, builds: [{BUILD}], cpus: {min(8, os.cpu_count())}}}
"""


def containers():
    names = ["docker", "ps", "--all", "--format={{.Names}}", f"--filter=name={NAME}-"]
    return subprocess.run(names, capture_output=True, text=True, check=True).stdout.split()


@pytest.fixture
def devices(tmp_path):
    before = containers()
    path = tmp_path / "devices.yaml"
    path.write_text(DEVICES)
    yield path
    assert set(containers()) <= set(before)


def test_the_place(pytester, devices):
    pytester.makepyfile(
        """
import pytest

@pytest.mark.parametrize("attempt", [1, 2])
@pytest.mark.dut(impact="reversible")
def test_files(dut, attempt):
    with pytest.raises(FileNotFoundError):
        dut.read("/etc/enigma2/mark")
    dut.write("/etc/enigma2/mark", b"\\x00\\xff")
    assert dut.read("/etc/enigma2/mark") == b"\\x00\\xff"

def test_no_network_and_no_rights(dut):
    assert dut.run(["ls", "/sys/class/net"]).stdout.split() == ["lo"]
    status = dut.read("/proc/self/status").decode()
    assert "CapEff:\\t0000000000000000" in status
    assert "NoNewPrivs:\\t1" in status

def test_time_limit(dut):
    with pytest.raises(TimeoutError):
        dut.run(["sleep", "30"], timeout=1)

def test_the_real_module(dut):
    source = '''
import _enigma, enigma
result = [_enigma.__spec__.origin, enigma.getDesktop(0).size().width(), type(session).__name__]
'''
    assert dut.python(source) == ["built-in", 1280, "Session"]

def test_mistake_in_the_code(dut):
    with pytest.raises(Exception, match="NameError: name 'nothing'"):
        dut.python("nothing")
    assert dut.python("result = 1") == 1

def test_enigma2_that_ends(dut):
    with pytest.raises(Exception, match="enigma2 ended with exit code 7"):
        dut.python("import os; os._exit(7)")
"""
    )

    result = pytester.runpytest_subprocess(f"--dut-config={devices}", "--dut-impact=reversible")

    result.assert_outcomes(passed=7)


@pytest.mark.parametrize("how", [signal.SIGINT, signal.SIGKILL])
def test_stopped_halfway(pytester, devices, how):
    """No container stays behind, neither after Ctrl-C nor when pytest is killed."""
    pytester.makepyfile(
        """
import pathlib, time

def test_it(dut):
    dut.python("result = 1")
    pathlib.Path("started").touch()
    time.sleep(120)
"""
    )
    before = set(containers())
    process = subprocess.Popen(
        [sys.executable, "-m", "pytest", f"--dut-config={devices}"],
        cwd=pytester.path,
        stdout=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        wait_until((pytester.path / "started").exists, 90, "the test to start")
        assert set(containers()) - before
        if how == signal.SIGINT:
            os.killpg(process.pid, how)  # like a terminal does: to the whole group
            assert process.wait(60) == pytest.ExitCode.INTERRUPTED
        else:
            process.kill()
            wait_until(lambda: set(containers()) <= before, 30, "the container to go away")
        assert set(containers()) <= before
    finally:
        process.kill()


def test_commit_with_c_plus_plus(pytester, devices):
    # This commit has older C++ than the build.
    pytester.makepyfile(
        """
import pytest

@pytest.mark.dut("enigma2.commit=1a768f984")
def test_it(dut): pass
"""
    )

    result = pytester.runpytest_subprocess(f"--dut-config={devices}")

    result.stdout.fnmatch_lines(["*test_it: error: commit 1a768f984*need a new build: *"])


def test_replay_of_t01(devices):
    result = subprocess.run(
        [sys.executable, "-m", "dvb_testfarm.replay", "102bb5737b"]
        + ["replays/t01_saved_empty_setting.py", f"--dut-config={devices}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout
    for line in (
        r"::test_empty_value +failed at 2801f1a328af +passed at 102bb5737b8a",
        r"::test_ordinary_value \(control\) +passed at 2801f1a328af +passed at 102bb5737b8a",
    ):
        assert re.search(line, result.stdout)
    assert "enigma2 says that nothing changed" in result.stdout


def test_the_example_of_the_first_run(devices):
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "examples/test_first_run.py", f"--dut-config={devices}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert "2 passed" in result.stdout, result.stdout


def test_a_recording_with_a_name_that_is_not_utf8(pytester, devices):
    """An old SWIG crashes on the text of a label; that of a receiver does not."""
    devices.write_text(devices.read_text().replace(BUILD, pc.DEFAULT_BUILD))
    pytester.makepyfile(
        r"""
import pytest

pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")

@pytest.mark.parametrize("name", [r"caf\351", "ordinary"])  # é in Latin-1
def test_recordings(dut, screens, name):
    folder = "/media/hdd/movie"
    dut.run(["sh", "-c", f"mkdir {folder}; printf 0 >\"$(printf '{folder}/{name}.ts')\""])
    recordings = screens.open("recordings")
    source = "result = [entry[0].getPath() for entry in session.current_dialog['list'].list]"
    assert dut.python(source)[-1].endswith(".ts")
    recordings.close()
"""
    )

    result = pytester.runpytest_subprocess(f"--dut-config={devices}", "--dut-impact=reversible")

    result.assert_outcomes(passed=2)


def test_replay_of_a_diff(tmp_path, devices):
    (tmp_path / "new.diff").write_text(
        "diff --git a/lib/python/Tools/Example.py b/lib/python/Tools/Example.py\n"
        "new file mode 100644\n--- /dev/null\n+++ b/lib/python/Tools/Example.py\n"
        "@@ -0,0 +1 @@\n+ANSWER = 42\n"
    )
    (tmp_path / "test_it.py").write_text(
        "def test_it(dut):\n"
        "    assert dut.python('from Tools.Example import ANSWER; result = ANSWER') == 42\n"
    )

    command = [sys.executable, "-m", "dvb_testfarm.replay", f"{BUILD}+new.diff", "test_it.py"]
    result = subprocess.run(
        [*command, f"--dut-config={devices}"], cwd=tmp_path, capture_output=True, text=True
    )

    assert result.returncode == 0, result.stdout
    assert re.search(r"failed at 2801f1a328af +passed at 2801f1a328af\+[0-9a-f]{12}", result.stdout)
