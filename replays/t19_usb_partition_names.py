# SPDX-License-Identifier: GPL-2.0-or-later
"""An image for a slot on a usb disk.

    python -m dvb_testfarm.replay ofgwrite.commit=76eefe7 replays/t19_usb_partition_names.py \
        --dut-config replays/devices.yaml

ofgwrite, commit 76eefe7. Linux puts a `p` between the name of a disk and the
number of a partition only when the name ends in a digit: mmcblk0p1, but sda1.
ofgwrite always put it there. It found the slot in the table of a usb disk, and
then looked for /dev/sdap1, which does not exist. Nothing was written.

No receiver is involved: the disks are files in a container. See docs/flash.md.
"""

import pytest

from dvb_testfarm.modules.flash import Disk
from dvb_testfarm.replay import control

pytestmark = pytest.mark.dut("flash.pretend", impact="safe")

# The memory of the receiver, with the system that runs. Its slot has another number.
INSIDE = Disk("mmcblk0", ("boot", "kernel1", "rootfs1"))
SLOT = 2


def slot_on(name):
    return Disk(name, ("startup", f"kernel{SLOT}", f"rootfs{SLOT}"))


@pytest.mark.parametrize("name", ["sda", "sdb"])
def test_slot_on_a_usb_disk(dut, name):
    flashed = dut.flash(INSIDE, slot_on(name), slot=SLOT)

    assert flashed.device("kernel") == f"/dev/{name}2"
    assert flashed.device("rootfs") == f"/dev/{name}3"
    assert flashed.written == {f"{name}2": "kernel", f"{name}3": "system"}
    assert flashed.code == 0


def test_more_systems_on_one_partition(dut):
    disk = Disk(
        "sda",
        ("linuxkernel2", "linuxkernel3", "userdata"),
        {"userdata": ["linuxrootfs2", "linuxrootfs3"]},
    )
    flashed = dut.flash(disk, slot=2, running="/dev/sda3", folder="linuxrootfs3")

    assert flashed.device("kernel") == "/dev/sda1"
    assert flashed.written == {"sda1": "kernel", "sda3": "system in linuxrootfs2"}


@control
@pytest.mark.parametrize("name", ["mmcblk1", "nvme0n1"])
def test_disk_with_a_digit_at_the_end(dut, name):
    flashed = dut.flash(INSIDE, slot_on(name), slot=SLOT)

    assert flashed.device("kernel") == f"/dev/{name}p2"
    assert flashed.written == {f"{name}p2": "kernel", f"{name}p3": "system"}
    assert flashed.code == 0
