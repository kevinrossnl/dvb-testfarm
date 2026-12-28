# SPDX-License-Identifier: GPL-2.0-or-later
"""The real ofgwrite, in the real container. Skipped without Docker, and in CI."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NAME = os.environ.get("DVB_TESTFARM_FLASH_NAME", "dvb-testfarm-flash")


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")


def containers():
    names = ["docker", "ps", "--all", "--format={{.Names}}", f"--filter=name={NAME}-"]
    return set(subprocess.run(names, capture_output=True, text=True, check=True).stdout.split())


@pytest.fixture
def devices(tmp_path):
    before = containers()
    path = tmp_path / "devices.yaml"
    path.write_text(f"devices: {{flash: {{kind: flash, settings: {{name: {NAME}}}}}}}\n")
    yield path
    assert containers() <= before


def test_replay_of_t19(devices):
    result = subprocess.run(
        [sys.executable, "-m", "dvb_testfarm.replay", "ofgwrite.commit=76eefe7"]
        + ["replays/t19_usb_partition_names.py", f"--dut-config={devices}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout
    for test in (r"usb_disk\[sda\]", r"usb_disk\[sdb\]", "one_partition"):
        assert re.search(rf"{test} +failed at 0fbcc60b89f1 +passed at 76eefe77b55b", result.stdout)
    assert "Using /dev/sdap2 as kernel device" in result.stdout


def test_the_place(pytester, devices):
    pytester.makepyfile(
        """
import re
import pytest
from dvb_testfarm.modules.flash import Disk, FlashRefused

pytestmark = pytest.mark.dut("flash.pretend", impact="safe")
MEMORY = Disk("mmcblk0", ("boot", "kernel1", "rootfs1", "kernel2", "rootfs2"))

def test_second_slot(dut):
    flashed = dut.flash(MEMORY, slot=2)
    assert flashed.written == {"mmcblk0p4": "kernel", "mmcblk0p5": "system"}
    assert flashed.code == 0 and not flashed.restarted
    assert dut.flash(MEMORY, slot=2) == flashed

def test_only_looking(dut):
    flashed = dut.flash(MEMORY, slot=2, write=False)
    assert flashed.device("rootfs") == "/dev/mmcblk0p5"
    assert flashed.written == {}

@pytest.mark.parametrize("slot", [0, None])
def test_slot_0(dut, slot):
    with pytest.raises(FlashRefused):
        dut.flash(MEMORY, slot=slot)

def test_the_system_that_runs(dut):
    flashed = dut.flash(MEMORY, slot=1)
    assert flashed.written == {}

def test_nothing_to_harm(dut):
    status = dut.read("/proc/self/status").decode()
    assert re.search(r"CapBnd:\\t0+\\n", status) and "NoNewPrivs:\\t1" in status
    assert dut.run(["find", "/dev", "-type", "b"]).stdout == ""
    assert dut.run(["ls", "/sys/class/net"]).stdout.split() == ["lo"]
    # The real system refuses, without the library that pretends.
    tries = '''
import ctypes, errno, os
libc = ctypes.CDLL(None, use_errno=True)
def refused(call, *arguments):
    return call(*arguments) == -1 and ctypes.get_errno() == errno.EPERM
result = [
    refused(libc.reboot, 0),  # not a valid number either: without rights it does not get there
    refused(libc.mount, b"/dev/sda1", b"/pretend", b"ext4", 0, None),
    refused(libc.umount2, b"/proc", 2),
    refused(libc.pivot_root, b"/pretend", b"/pretend"),
    refused(libc.mknod, b"/pretend/disk", 0o60600, os.makedev(8, 0)),
    refused(libc.syscall, 246, 0, 0, None, 0),  # kexec_load
]
try:
    open("/mark", "w")
except OSError as error:
    result.append(error.errno == errno.EROFS)
print(result)
'''
    done = dut.run(["python3", "-I", "-c", tries])
    assert done.stdout.strip() == str([True] * 7), done
"""
    )

    result = pytester.runpytest_subprocess(f"--dut-config={devices}")

    result.assert_outcomes(passed=6)
