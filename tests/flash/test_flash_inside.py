# SPDX-License-Identifier: GPL-2.0-or-later
"""The disks that pretend, and the check that nothing else can be reached."""

import json
import shutil
import struct
import subprocess
import sys
import zlib

import pytest

STATUS = """Name:\tpython3
CapInh:\t0000000000000000
CapPrm:\t0000000000000000
CapEff:\t0000000000000000
CapBnd:\t0000000000000000
CapAmb:\t0000000000000000
NoNewPrivs:\t1
Seccomp:\t2
"""
MOUNTS = """\
3801 3022 0:86 / / ro,relatime - overlay overlay rw,lowerdir=/x
3803 3801 0:354 / /proc rw,nosuid,nodev,noexec,relatime - proc proc rw
3804 3801 0:355 / /dev rw,nosuid - tmpfs tmpfs rw,size=65536k,mode=755
3806 3801 0:357 / /sys ro,nosuid,nodev,noexec,relatime - sysfs sysfs ro
3810 3801 0:128 /docker-init /usr/sbin/docker-init ro,relatime - overlay overlay rw
3811 3801 0:372 / /pretend rw,nosuid,nodev,noexec,relatime - tmpfs tmpfs rw,size=262144k
3813 3801 8:64 /data/hosts /etc/hosts ro,relatime - ext4 /dev/sde rw
"""


def look(inside, status=STATUS, mounts=MOUNTS, devices=(), user=65534):
    return inside.dangers(status, mounts, devices, user)


def test_a_closed_container_is_no_danger(inside):
    assert look(inside) == []


@pytest.mark.parametrize("name", ["CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"])
def test_any_right_is_a_danger(inside, name):
    status = STATUS.replace(f"{name}:\t0000000000000000", f"{name}:\t0000000000200000")

    assert look(inside, status) == [f"this process has rights: {name}"]
    assert look(inside, STATUS.replace(f"{name}:", "Other:")) == [
        f"this process has rights: {name}"
    ]


@pytest.mark.parametrize(
    "change, danger",
    [
        ({"status": STATUS.replace("NoNewPrivs:\t1", "NoNewPrivs:\t0")}, "can get more rights"),
        ({"status": STATUS.replace("Seccomp:\t2", "Seccomp:\t0")}, "are not filtered"),
        ({"user": 0}, "runs as root"),
        ({"devices": ["/dev/sda"]}, "there is a disk: /dev/sda"),
        ({"mounts": MOUNTS.replace("/ / ro,", "/ / rw,")}, "can be written to"),
        (
            {"mounts": MOUNTS + "9 3801 8:64 /home /data rw,relatime - ext4 /dev/sde rw\n"},
            "a folder from outside is mounted: /data",
        ),
    ],
)
def test_every_other_opening_is_a_danger(inside, change, danger):
    (found,) = look(inside, **change)

    assert danger in found


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="looks at /proc")
def test_the_program_refuses_to_run_on_this_computer(inside):
    """No container: it must stop before it even reads what to do."""
    done = subprocess.run(
        [sys.executable, "-I", inside.__file__],
        input="not JSON",
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert done.returncode == 1
    assert "ofgwrite does not run here: " in done.stderr
    assert "JSON" not in done.stderr


@pytest.mark.parametrize(
    "disk, name",
    [
        ("sda", "sda1"),
        ("hdb", "hdb1"),
        ("mmcblk0", "mmcblk0p1"),
        ("nvme0n1", "nvme0n1p1"),
    ],
)
def test_partition_name(inside, disk, name):
    assert inside.partition_name(disk, 1) == name


def test_partition_table(inside):
    table, size = inside.partition_table(["kernel1", "rootfs1"])

    assert table[510:512] == b"\x55\xaa" and table[450] == 0xEE
    header, entries = table[512:604], table[1024:]
    assert header[:8] == b"EFI PART"
    assert struct.unpack_from("<I", header, 88)[0] == zlib.crc32(entries)
    without = header[:16] + bytes(4) + header[20:]
    assert struct.unpack_from("<I", header, 16)[0] == zlib.crc32(without)
    names = [entries[at + 56 : at + 128].decode("utf-16-le").rstrip("\0") for at in (0, 128)]
    assert names == ["kernel1", "rootfs1"]
    first, last = (struct.unpack_from("<QQ", entries, at + 32) for at in (0, 128))
    assert (first[1] - first[0] + 1) * 512 == inside.KERNEL_SIZE
    assert first[1] + 1 == last[0] and last[1] * 512 < size


@pytest.mark.skipif(not shutil.which("sfdisk"), reason="needs sfdisk")
def test_partition_table_according_to_sfdisk(inside, tmp_path):
    table, size = inside.partition_table(["startup", "kernel2", "rootfs2"], "sda")
    inside.sparse(tmp_path / "disk", table, size)

    done = subprocess.run(
        ["sfdisk", "--json", tmp_path / "disk"], capture_output=True, text=True, check=True
    )
    found = json.loads(done.stdout)["partitiontable"]
    assert found["label"] == "gpt"
    assert [part["name"] for part in found["partitions"]] == ["startup", "kernel2", "rootfs2"]


@pytest.fixture
def disks(inside, tmp_path):
    root = tmp_path / "pretend"
    root.mkdir()
    task = {
        "disks": [
            {
                "name": "sda",
                "partitions": ["kernel2", "userdata"],
                "folders": {"userdata": ["linuxrootfs1", "linuxrootfs2"]},
            }
        ],
        "cmdline": "root=/dev/sda2",
        "model": "example",
    }
    inside.make(task, root)
    return root


def test_what_was_written(inside, disks):
    before = inside.state(disks)
    assert set(before) == {"sda", "sda1", "sda2"}
    assert inside.describe(before, inside.state(disks)) == {}

    with (disks / "dev/sda1").open("r+b") as kernel:
        kernel.write(inside.NEW_KERNEL)
    system = disks / "content/sda2/linuxrootfs2"
    shutil.rmtree(system)
    inside.fill(system, inside.NEW_FILES)

    assert inside.describe(before, inside.state(disks)) == {
        "sda1": "kernel",
        "sda2": "system in linuxrootfs2",
    }


def test_what_was_written_wrong(inside, disks):
    before = inside.state(disks)
    (disks / "dev/sda1").write_bytes(inside.NEW_KERNEL)  # smaller than the partition was
    with (disks / "dev/sda").open("r+b") as disk:
        disk.write(b"x")
    (disks / "dev/sdap1").write_bytes(b"")
    inside.fill(disks / "content/sda2/linuxrootfs1", inside.NEW_FILES)  # over the old one

    written = inside.describe(before, inside.state(disks))

    assert written.pop("sda2").startswith("something else than the system: linuxrootfs1/")
    assert written == {
        "sda": "something else than the kernel",
        "sda1": "something else than the kernel",
        "sdap1": "a new file, where no disk is",
    }
