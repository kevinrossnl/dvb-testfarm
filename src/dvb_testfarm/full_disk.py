# SPDX-License-Identifier: GPL-2.0-or-later
"""A folder that is full: the fixture `full_disk`. docs/recording.md explains it.

Every container has a small disk in memory, /dev/shm. The folder moves there, a link
takes its place, and one large file leaves as much room as the test wants. So the
kernel itself says that the disk is full, and no extra rights are needed.
"""

import pytest

from .outcome import NoResult, Reason

HOME = "/dev/shm/dvb-testfarm"

# Runs on the device: FOLDER KB. It prints how many kB are free then.
FILL = rf"""
import os, shutil, sys

folder, wanted = os.path.abspath(sys.argv[1]), int(sys.argv[2]) * 1024
home, room, rest = "{HOME}", "{HOME}/disk", "{HOME}/rest"

def free():
    disk = os.statvfs(home)
    return disk.f_bavail * disk.f_frsize

if os.path.realpath(folder) != room:
    if os.path.exists(room):
        sys.exit("another folder is on the full disk already")
    if os.path.realpath(folder) != folder or os.path.ismount(folder) or folder == "/":
        sys.exit(f"{{folder}}: only an ordinary folder can be full, not a link or a disk")
    os.makedirs(home, exist_ok=True)
    os.makedirs(folder, exist_ok=True)
    try:
        shutil.copytree(folder, room, symlinks=True)
    except shutil.Error:
        sys.exit(f"{{folder}}: what is in it does not fit on a disk of 64 MB")
    for path, folders, files in os.walk(folder):
        for name in ["", *folders, *files]:
            old = os.path.normpath(os.path.join(path, name))
            info = os.lstat(old)
            os.chown(room + old[len(folder):], info.st_uid, info.st_gid, follow_symlinks=False)
    shutil.rmtree(folder)
    os.symlink(room, folder)

with open(rest, "ab") as file:
    size = os.path.getsize(rest)
    left = size + free() - wanted
    if left < 0:
        sys.exit(f"there are only {{(size + free()) // 1024}} kB")
    if left < size:
        os.truncate(rest, left)
    elif left > size:
        os.posix_fallocate(file.fileno(), 0, left)
print(free() // 1024)
"""


class FullDisk:
    """A folder with little room left."""

    def __init__(self, dut, folder):
        self._dut, self.folder = dut, folder

    def free(self, kb):
        """Leave this much room from now on; return how much there really is.

        It is a multiple of 4 kB, because that is how the disk is divided.
        """
        if kb < 0:
            raise ValueError("a disk cannot have less than nothing left")
        done = self._dut.run(["python3", "-c", FILL, self.folder, str(kb)])
        if done.code:
            reason = (done.stderr.strip().splitlines() or ["unknown"])[-1]
            raise NoResult(Reason.ERROR, f"full_disk: {reason}", repeat=False)
        return int(done.stdout)


@pytest.fixture
def full_disk(dut):
    """Return a function (folder, free_kb=0) that makes a folder on the device full."""
    if not getattr(dut, "container", None):
        pytest.skip("full_disk needs a device in a container; it moves the folder")

    def fill(folder, free_kb=0):
        disk = FullDisk(dut, folder)
        disk.free(free_kb)
        return disk

    return fill
