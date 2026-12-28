# SPDX-License-Identifier: GPL-2.0-or-later
"""The documentation names what a test can do, and what can be written down."""

from pathlib import Path

from dvb_testfarm import reception
from dvb_testfarm.clock import ACTION as CLOCK
from dvb_testfarm.modules.usbswitch import ACTION as USB

TEXT = (Path(__file__).resolve().parents[2] / "docs/recording.md").read_text(encoding="utf-8")


def test_every_signal_is_explained():
    kinds = [f"{reception.PREFIX}{kind}" for kind in reception.KINDS]
    assert [kind for kind in kinds if f"\n| `{kind}` |" not in TEXT] == []
    values = (*reception.SWITCHES, *reception.ANTENNA)
    assert [value for value in values if f"`{value}`" not in TEXT] == []


def test_every_action_is_explained():
    assert [
        action
        for action in (CLOCK, USB)
        if f"`{action}` in\n`forbidden`" not in TEXT and f"`{action}` in `forbidden`" not in TEXT
    ] == []
