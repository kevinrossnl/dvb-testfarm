# SPDX-License-Identifier: GPL-2.0-or-later
"""A folder that is full. The script runs on this computer, in a small disk in memory."""

import errno
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from dvb_testfarm import full_disk
from dvb_testfarm.outcome import NoResult


@pytest.fixture
def dut(tmp_path):
    """A device whose /dev/shm is a disk of 1 MB, made in a user namespace of its own."""
    disk = tmp_path / "shm"
    disk.mkdir()
    space = ["unshare", "--user", "--map-root-user", "--mount", "sh", "-c"]
    mount = f"mount -t tmpfs -o size=1m none {disk} && echo ready && exec sleep 600"
    holder = subprocess.Popen([*space, mount], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        if holder.stdout.readline() != b"ready\n":
            pytest.skip("this computer does not let a user mount a disk in memory")

        def run(command):
            command = [word.replace("/dev/shm", str(disk)) for word in command]
            if command[0] == "python3":
                command[0] = sys.executable
            inside = ["nsenter", f"--target={holder.pid}", "--user", "--mount"]
            done = subprocess.run([*inside, *command], capture_output=True, text=True)
            return SimpleNamespace(code=done.returncode, stdout=done.stdout, stderr=done.stderr)

        yield SimpleNamespace(run=run, container="x")
    finally:
        holder.kill()
        holder.communicate()


WRITE = """
import os, sys
try:
    with open(sys.argv[1], "wb") as file:
        file.write(bytes(int(sys.argv[2]) * 1024))
except OSError as error:
    print(error.errno)
"""


def test_a_folder_that_becomes_full(dut, tmp_path):
    folder = tmp_path / "settings"
    (folder / "deep").mkdir(parents=True)
    (folder / "deep/file").write_text("kept")
    (folder / "link").symlink_to("deep/file")
    (folder / "deep/file").chmod(0o600)

    def write(name, kb):
        return dut.run([sys.executable, "-c", WRITE, f"{folder}/{name}", str(kb)]).stdout.strip()

    disk = full_disk.FullDisk(dut, str(folder))
    assert disk.free(100) == 100

    assert dut.run(["cat", f"{folder}/link"]).stdout == "kept"
    assert dut.run(["stat", "-c", "%a", f"{folder}/deep/file"]).stdout == "600\n"
    assert write("a", 60) == ""
    assert write("b", 60) == str(errno.ENOSPC)
    assert disk.free(0) == 0
    assert write("c", 1) == str(errno.ENOSPC)
    assert disk.free(500) == 500
    assert write("c", 400) == ""
    with pytest.raises(NoResult, match="there are only"):
        disk.free(5000)
    with pytest.raises(ValueError):
        disk.free(-1)
    with pytest.raises(NoResult, match="another folder is on the full disk already"):
        full_disk.FullDisk(dut, str(tmp_path / "other")).free(0)


def test_what_cannot_be_full(dut, tmp_path):
    (tmp_path / "link").symlink_to(tmp_path)
    for folder in ("/", "/proc", str(tmp_path / "link")):
        with pytest.raises(NoResult, match="only an ordinary folder"):
            full_disk.FullDisk(dut, folder).free(0)
    (tmp_path / "large").mkdir()
    (tmp_path / "large/file").write_bytes(os.urandom(2 << 20))
    with pytest.raises(NoResult, match="does not fit"):
        full_disk.FullDisk(dut, str(tmp_path / "large")).free(0)
    assert (tmp_path / "large/file").stat().st_size == 2 << 20


def test_only_in_a_container(pytester):
    pytester.makepyfile(
        """
import pytest

@pytest.fixture
def dut():
    return object()

def test_it(full_disk): pass
"""
    )
    result = pytester.runpytest_subprocess("-rs")
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*needs a device in a container*"])
