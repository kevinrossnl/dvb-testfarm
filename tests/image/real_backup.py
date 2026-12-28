# SPDX-License-Identifier: GPL-2.0-or-later
"""Make a backup, put it back and make it again. test_real_image.py runs this.

enigma2 does the work, with its own screens. It wants a disk for the backup, and
a container has none, so the test says that a folder is a disk.
"""

import hashlib
import io
import tarfile

import pytest
from packages import lasting

from dvb_testfarm.wait import wait_until

pytestmark = pytest.mark.dut("enigma2.python", "enigma2.restart", "kind=image", impact="reversible")

DISK = "/media/hdd"
CHANGE = """
from Components.config import config, configfile

config.usage.numberZapTimeoutFirst.value = VALUE
config.usage.numberZapTimeoutFirst.save()
configfile.save()
"""
READ = """
from Components.config import config

result = config.usage.numberZapTimeoutFirst.value
"""
BACKUP = f"""
from types import SimpleNamespace
from Screens import BackupRestore

disk = SimpleNamespace(mountpoint="{DISK}", description="example")
BackupRestore.harddiskmanager.getMountedPartitions = lambda *words, **names: [disk]

def done(answer=None):
    open("/tmp/backup-done", "w").write(str(answer))

session.openWithCallback(done, BackupRestore.BackupScreen, runBackup=True)
result = f"{{BackupRestore.getBackupPath()}}/{{BackupRestore.getBackupFilename()}}"
"""
RESTORE = """
from Screens.BackupRestore import RestoreMenu

menu = session.open(RestoreMenu)
menu.sel = NAME
menu.CB_startRestore(True)
"""


def make_backup(dut):
    """Return the path of the backup, and {path: (mode, fingerprint)} of what is in it."""
    dut.run(["rm", "-f", "/tmp/backup-done"])
    path = dut.python(BACKUP)
    wait_until(lambda: dut.run(["test", "-s", "/tmp/backup-done"]).code == 0, 60, "the backup")
    assert dut.read("/tmp/backup-done") == b"True"
    with tarfile.open(fileobj=io.BytesIO(dut.read(path))) as archive:
        content = {}
        for member in archive:
            data = archive.extractfile(member).read() if member.isfile() else b""
            if member.name == "etc/enigma2/settings":
                data = b"\n".join(lasting(data))
            # Putting back sets the rights of this one, on purpose.
            mode = None if member.name == "etc/auto.network" else member.mode
            content[member.name] = mode, hashlib.sha256(data).hexdigest(), member.linkname
    return path, content


def test_the_same_backup_after_putting_it_back(dut):
    dut.run(["mkdir", "-p", DISK])
    dut.python(CHANGE.replace("VALUE", "4500"))
    dut.write("/etc/enigma2/example.cfg", b"example=yes\n")
    dut.restart()
    path, first = make_backup(dut)
    assert "etc/enigma2/example.cfg" in first

    dut.python(CHANGE.replace("VALUE", "1500"))
    dut.write("/etc/enigma2/example.cfg", b"example=no\n")
    dut.write("/etc/enigma2/new.cfg", b"made=later\n")

    dut.python(RESTORE.replace("NAME", repr(path.rpartition("/")[2])))
    dut.wait_for_the_end()
    dut.restart()

    assert dut.python(READ) == 4500
    assert dut.read("/etc/enigma2/example.cfg") == b"example=yes\n"
    with pytest.raises(FileNotFoundError):
        dut.read("/etc/enigma2/new.cfg")
    second = make_backup(dut)[1]
    assert {
        name: (first.get(name), second.get(name))
        for name in first.keys() | second.keys()
        if first.get(name) != second.get(name)
    } == {}
