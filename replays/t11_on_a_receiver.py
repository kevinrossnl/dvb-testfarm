# SPDX-License-Identifier: GPL-2.0-or-later
"""A crash while enigma2 looks at what is in the boot slots, with real slots.

    python -m dvb_testfarm.replay 825b2f3a12 replays/t11_on_a_receiver.py \
        --dut-config devices.yaml --dut-impact=disruptive --dut=NAME

The same commit as in t11_multiboot_slot_scan.py, but nothing stands in for `mount` here:
enigma2 mounts the real slots. On a receiver that starts with kexec all images are on
one partition. There `ismount` missed the mount, the slot stayed mounted, and removing
the temporary folder raised "Device or resource busy".

It runs in a test image, because the version before the commit crashes and leaves a slot
mounted. The start back to the default image takes that away.

It needs `enigma2.python` and `enigma2.commit` in a test image. As long as a
place does not offer those there, this test proves nothing: it is skipped, or has no result.
"""

import pytest

from dvb_testfarm.replay import control
from dvb_testfarm.wait import wait_until

pytestmark = pytest.mark.dut(
    "multiboot.image=openatv",
    "enigma2.python",
    impact="disruptive",
    does="Restarts the receiver into a test image, and lets enigma2 mount every slot there",
    actions=["reboot"],
)

SCAN = """
import sys
from Tools.MultiBoot import MultiBoot

sys.dvb_testfarm_images = None

def done(images):
    sys.dvb_testfarm_images = {slot: image["status"] for slot, image in images.items()}

MultiBoot.getSlotImageList(done)
"""
IMAGES = "import sys; result = sys.dvb_testfarm_images"
SLOTS = "from Tools.MultiBoot import MultiBoot; result = list(MultiBoot.bootSlotsKeys)"


def mounted(dut):
    """The temporary folders that a slot is still mounted on."""
    lines = dut.read("/proc/self/mountinfo").decode().splitlines()
    return [line.split()[4] for line in lines if "/MultiBoot_" in line.split()[4]]


@control
def test_there_are_slots_on_one_partition(dut):
    """Without those the fault cannot show, and the other test would prove nothing."""
    assert len(dut.python(SLOTS)) > 1
    assert b"rootsubdir=" in dut.read("/proc/cmdline")


def test_every_slot_is_listed_and_unmounted(dut):
    slots = dut.python(SLOTS)
    dut.python(SCAN)

    # A crash of enigma2 comes out of `dut.python` as an error, and fails the test.
    images = wait_until(lambda: dut.python(IMAGES), 60, "the list of slots")
    assert sorted(images) == sorted(slots)
    assert mounted(dut) == []
