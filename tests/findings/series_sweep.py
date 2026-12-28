# SPDX-License-Identifier: GPL-2.0-or-later
"""T2 and T10 everywhere: every key on every screen, and every screen left too early.

    pytest tests/findings/series_sweep.py --dut-config DEVICES --dut-impact=reversible \
        --dut-need=enigma2.variant=openpli -s

This takes an hour for one variant. Do a part of it with PART=2/6 (the second of six
parts), one screen with ONLY=AudioSelection, and stop earlier with MINUTES=10.

It passes when there was a round at all: errors are only candidates. docs/findings.md
tells what to do with them.
"""

import os

import pytest

from dvb_testfarm.findings.sweep import Sweep

from . import home

pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")

ICONS = "/usr/share/enigma2/MetrixHD"
# What an image has, and enigma2 on the pc lacks. Without it the list of timers does not open.
COMPLETE = f"""
mkdir -p /etc/opkg /var/lib/opkg /dev/uuid
[ -e /var/lib/opkg/status ] || : >/var/lib/opkg/status
[ ! -d {ICONS}/FHD/icons ] || cp -n {ICONS}/FHD/icons/timer_* {ICONS}/icons/
"""


@pytest.mark.parametrize("late", [0, 1], ids=["every key", "leave early"])
def test_everywhere(dut, late):
    home.fill(dut)
    everywhere(dut, late, home.FILL)


@pytest.mark.dut("pretend-tuner")
@pytest.mark.parametrize("late", [0, 1], ids=["every key", "leave early"])
def test_while_a_channel_plays(dut, late):
    """Much code only runs with a channel on: the same with a tuner that pretends."""
    everywhere(dut, late, home.watch(dut))


def everywhere(dut, late, after_start):
    assert dut.run(["sh", "-c", COMPLETE]).code in (0, 1)
    sweep = Sweep(dut, late=late, after_start=after_start)
    found = sweep.everything()
    part, parts = map(int, os.environ.get("PART", "1/1").split("/"))
    only = os.environ.get("ONLY", "")
    ways = [way for way in found["screens"] if only in way][part - 1 :: parts]

    result = sweep.run(ways, minutes=float(os.environ.get("MINUTES", 90)))

    print(f"\n{result.table()}")
    for error in result.errors.values():
        print(f"\n{error.crash.details}")
    for name, why in found["trouble"].items():
        print(f"not looked at: {name}: {why}")
    assert result.opened and not result.broken
