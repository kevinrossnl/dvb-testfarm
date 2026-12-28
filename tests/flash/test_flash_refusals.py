# SPDX-License-Identifier: GPL-2.0-or-later
"""When an image must not be written."""

import dataclasses
import datetime

import pytest

from dvb_testfarm.config import Device
from dvb_testfarm.modules.flash import (
    Approval,
    FlashRefused,
    Image,
    Plan,
    WayBack,
    check_real_flash,
    flash_arguments,
    reasons_against,
    slot_number,
    slot_of_file,
    target,
)
from dvb_testfarm.needs import Impact

TODAY = datetime.date(2026, 5, 4)
DIGEST = "ab" * 32


def line(slot, kernel=None):
    return f"kernel={kernel or f'/linuxrootfs{slot}/zImage'} root=/dev/mmcblk0p4 " + (
        f"rootsubdir=linuxrootfs{slot}\n"
    )


# All systems on one partition, each in a folder. Slot 0 is the one for recovery.
STARTUP = {
    "STARTUP": line(1),
    "STARTUP_RECOVERY": line(0, "/zImage"),
    "STARTUP_1": line(1),
    "STARTUP_2": line(2),
    "STARTUP_3": line(3),
}


def plan(**changes):
    """Return a plan in which everything is in order, apart from the changes."""
    device = Device(
        name="example",
        kind="receiver",
        model="vusolo4k",
        role="free",
        impact=Impact.DISRUPTIVE,
    )
    values = {
        "device": device,
        "slot": 2,
        "image": Image("vusolo4k", DIGEST),
        "startup": STARTUP,
        "running": ("/dev/mmcblk0p4", "linuxrootfs1"),
        "today": TODAY,
        "approval": Approval("example", 2, DIGEST, TODAY),
        "way_back": WayBack("example", "usb disk, started with the console", TODAY),
    }
    return Plan(**{**values, **changes})


def test_everything_in_order():
    assert reasons_against(plan()) == []


@pytest.mark.parametrize("slot", [0, -1, None, "", "0", "1", "R", 1.0, 0.0, True, False])
def test_slot_that_is_never_written(slot):
    with pytest.raises(FlashRefused):
        slot_number(slot)
    with pytest.raises(FlashRefused):
        check_real_flash(plan(slot=slot, approval=Approval("example", slot, DIGEST, TODAY)))
    with pytest.raises(FlashRefused):
        flash_arguments(slot, "/dev/mmcblk0p3", "", write=True)


def test_slot_0_says_why():
    assert reasons_against(plan(slot=0)) == [
        "slot 0 is the way back when something goes wrong; it is never written"
    ]


def test_slot_0_is_not_even_looked_for():
    with pytest.raises(FlashRefused, match="slot 0"):
        flash_arguments(0, "/dev/mmcblk0p3", "", write=False)


def test_arguments():
    assert flash_arguments(2, "/dev/sda3", "linuxrootfs1", write=True) == (
        "root=/dev/sda3 rootwait rw rootsubdir=linuxrootfs1",
        ["-k", "-r", "-m2"],
    )
    assert flash_arguments(None, "/dev/sda3", "", write=False)[1] == ["-k", "-r", "-n"]


@pytest.mark.parametrize(
    "changes, reason",
    [
        ({"slot": 1}, "slot 1 is what STARTUP starts"),
        ({"slot": 1}, "slot 1 is running now"),
        ({"slot": 4}, "does not say where slot 4 is"),
        # The number says 2, but it is the system for recovery.
        ({"startup": {**STARTUP, "STARTUP_2": line(0)}}, "is what STARTUP_RECOVERY starts"),
        ({"startup": {**STARTUP, "STARTUP_0": line(2)}}, "is what STARTUP_0 starts"),
        ({"startup": {**STARTUP, "STARTUP_FLASH": line(2)}}, "is what STARTUP_FLASH starts"),
        ({"startup": {**STARTUP, "STARTUP_2": line(2, "/zImage")}}, "the same kernel as"),
        ({"startup": {**STARTUP, "STARTUP_2": "nothing useful"}}, "does not say where slot 2 is"),
        ({"startup": {**STARTUP, "STARTUP": ""}}, "does not say what starts by default"),
        ({"startup": {"STARTUP_2": line(2)}}, "there is no STARTUP"),
        ({"running": (None, None)}, "it is not known what runs now"),
        ({"image": Image("vuuno4k", DIGEST)}, "the image is for vuuno4k"),
        ({"image": Image("vusolo4k", "cd" * 32)}, "the approval is for another image"),
        ({"approval": None}, "nobody approved this"),
        ({"approval": Approval("other", 2, DIGEST, TODAY)}, "for another device"),
        ({"approval": Approval("example", 3, DIGEST, TODAY)}, "for another slot"),
        (
            {"approval": Approval("example", 2, DIGEST, TODAY - datetime.timedelta(1))},
            "for another day",
        ),
        ({"way_back": None}, "it was never practised how to get this device back"),
        ({"way_back": WayBack("other", "usb disk", TODAY)}, "practised on another device"),
        ({"way_back": WayBack("example", " ", TODAY)}, "it is not written down how"),
        (
            {"way_back": WayBack("example", "usb disk", TODAY + datetime.timedelta(1))},
            "was not practised yet",
        ),
    ],
)
def test_reason(changes, reason):
    assert any(reason in found for found in reasons_against(plan(**changes)))


@pytest.mark.parametrize(
    "field, value, reason",
    [
        ("role", "in-use", "not marked as a free test device"),
        ("role", None, "not marked as a free test device"),
        ("impact", Impact.REVERSIBLE, "does not allow disruptive tests"),
        ("forbidden", ("flash",), "forbids flash"),
        ("model", None, "example is None"),
    ],
)
def test_device_that_does_not_allow_it(field, value, reason):
    device = dataclasses.replace(plan().device, **{field: value})

    (found,) = reasons_against(plan(device=device))

    assert reason in found


def test_an_approval_works_once():
    first = plan()
    check_real_flash(first)

    with pytest.raises(FlashRefused, match="used already"):
        check_real_flash(first)


def test_a_refused_plan_does_not_use_the_approval():
    refused = plan(way_back=None)
    with pytest.raises(FlashRefused):
        check_real_flash(refused)

    assert refused.used == set()


@pytest.mark.parametrize(
    "name, slot",
    [
        ("STARTUP_2", 2),
        ("STARTUP_0", 0),
        ("STARTUP_LINUX_4_BOXMODE_12", 4),
        ("STARTUP", None),
        ("STARTUP_RECOVERY", None),
        ("STARTUP_ONCE", None),
        ("STARTUP_2.bak", None),
    ],
)
def test_slot_of_file(name, slot):
    assert slot_of_file(name) == slot


def test_target_between_quotes():
    text = "boot emmcflash0.kernel2 'userdataroot=/dev/x root=/dev/mmcblk0p7 rootwait rw'"

    assert target(text) == (("/dev/mmcblk0p7", None), None)
