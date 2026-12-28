# SPDX-License-Identifier: GPL-2.0-or-later
"""The real thing: commits of enigma2 that have to be built. That takes minutes.

Skipped without Docker, and on the machines of CI.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from dvb_testfarm.wait import wait_until

ROOT = Path(__file__).resolve().parents[2]
NAME = os.environ.get("DVB_TESTFARM_NAME", "dvb-testfarm-pc")


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")


def devices(folder, **settings):
    settings = {"name": NAME, "cpus": min(6, os.cpu_count()), "build": True, **settings}
    lines = "".join(f"      {name}: {value}\n" for name, value in settings.items())
    path = folder / "devices.yaml"
    path.write_text(
        f"devices:\n  pc:\n    kind: pc\n    settings:\n{lines}".replace("True", "true")
    )
    return path


def containers():
    command = ["docker", "ps", "--all", "--format={{.Names}}", f"--filter=name={NAME}-build-"]
    return set(subprocess.run(command, capture_output=True, text=True, check=True).stdout.split())


@pytest.mark.parametrize(
    "commit, replay",
    [
        ("fc0e2970f9", "t07_file_name_not_utf8"),
        ("d1762b8264", "t08_webp_colors"),
        ("89daf8f345", "t09_cut_off_bouquet"),
    ],
)
def test_replays(tmp_path, commit, replay):
    result = subprocess.run(
        [sys.executable, "-m", "dvb_testfarm.replay", commit, f"replays/{replay}.py"]
        + [f"--dut-config={devices(tmp_path)}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize("variant", ["openpli", "openvix"])
def test_other_variant_starts(pytester, variant):
    pytester.makepyfile(
        f"""
import pytest

@pytest.mark.dut("enigma2.python")
def test_it(dut):
    source = "from Components.SystemInfo import BoxInfo; result = BoxInfo.getItem('distro')"
    assert dut.python(source) == "{variant}"
    assert dut.picture().startswith(b"\\x89PNG")
"""
    )

    config = devices(pytester.path, variant=variant)
    pytester.runpytest_subprocess(f"--dut-config={config}").assert_outcomes(passed=1)


def test_killed_while_building(pytester, monkeypatch):
    """The container that compiles goes away with pytest, and no half build stays."""
    cache = pytester.path / "cache"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    pytester.makepyfile("def test_it(dut): pass\n")
    config = devices(pytester.path, variant="openpli")
    before = containers()
    process = subprocess.Popen(
        [sys.executable, "-m", "pytest", f"--dut-config={config}"],
        cwd=pytester.path,
        stdout=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        logs = cache / "dvb-testfarm/builds"
        wait_until(
            lambda: any("configure" in log.read_text() for log in logs.glob("*.log")),
            20 * 60,
            "the build to start",
        )
        assert containers() - before
        process.kill()
        wait_until(lambda: containers() <= before, 30, "the container to go away")
    finally:
        process.kill()
    assert not list(logs.glob("*.tar.gz"))
