# SPDX-License-Identifier: GPL-2.0-or-later
"""A crash while enigma2 looks at what is in the boot slots.

    python -m dvb_testfarm.replay 825b2f3a12 replays/t11_multiboot_slot_scan.py \
        --dut-config devices.yaml --dut-impact=reversible

openATV enigma2, commit 825b2f3a12. To show which image is in which slot,
enigma2 mounts the slots one after the other on a temporary folder. It only
unmounted when `ismount` said that something was mounted there, but `ismount`
does not see a mount from the same file system, as with images that share one
partition. The slot stayed mounted, and removing the folder at the end raised an
error that nobody caught: enigma2 crashed.

A container may not mount anything. Two small programs stand in for `mount` and
`umount`: they fill the folder with the files of a slot and empty it again. That
has the same effects that matter here: `ismount` says no, and the folder cannot
be removed as long as the slot is "mounted". The error is "not empty" instead of
"busy". Real slots need a receiver.
"""

import pytest

from dvb_testfarm.replay import control
from dvb_testfarm.wait import wait_until

pytestmark = pytest.mark.dut("enigma2.python", "kind=image", impact="reversible")

MOUNT = b"""#!/bin/sh
# mount [options] DEVICE FOLDER
while [ $# -gt 2 ]; do shift; done
echo "mount $1" >>/tmp/mounts
cp -r "$1"/. "$2"
"""
UMOUNT = b"""#!/bin/sh
echo "umount" >>/tmp/mounts
rm -r "$1"/*
"""

SCAN = """
from Tools import MultiBoot as module

module.MOUNT, module.UMOUNT = "/tmp/mount", "/tmp/umount"
multiBoot = module.MultiBoot
multiBoot.bootSlots = {
    slot: {"device": f"/tmp/slot{slot}", "cmdline": {"": ""}, "startupfile": {"": "STARTUP"}}
    for slot in SLOTS
}
multiBoot.bootSlotsKeys = SLOTS

def done(images):
    import json
    with open("/tmp/images", "w") as file:
        json.dump({slot: image["status"] for slot, image in images.items()}, file)

multiBoot.getSlotImageList(done)
"""


def scan(dut, slots):
    dut.write("/tmp/mount", MOUNT)
    dut.write("/tmp/umount", UMOUNT)
    dut.run(["chmod", "755", "/tmp/mount", "/tmp/umount"])
    for slot in slots:
        folder = f"/tmp/slot{slot}/usr/lib"
        dut.run(["mkdir", "-p", folder, f"/tmp/slot{slot}/usr/bin"])
        dut.write(f"{folder}/enigma.info", b"distro='example'\n")
    dut.python(SCAN.replace("SLOTS", repr(slots)))


def finished(dut):
    # enigma2 writes a crash log, shows a message and goes on.
    crash = dut.run(["sh", "-c", "cat /home/root/logs/*crash*.log"]).stdout
    errors = [line for line in crash.splitlines() if "OSError: " in line]
    assert not crash, f"enigma2 crashed: {errors or crash[-2000:]}"
    return dut.run(["test", "-s", "/tmp/images"]).code == 0


def test_every_slot_is_unmounted(dut):
    scan(dut, ["1", "2"])

    wait_until(lambda: finished(dut), 30, "the list of slots")
    calls = dut.read("/tmp/mounts").decode().splitlines()
    assert calls == ["mount /tmp/slot1", "umount", "mount /tmp/slot2", "umount"]


@control
def test_without_slots(dut):
    scan(dut, [])

    wait_until(lambda: finished(dut), 30, "the list of slots")
    assert dut.read("/tmp/images") == b"{}"
