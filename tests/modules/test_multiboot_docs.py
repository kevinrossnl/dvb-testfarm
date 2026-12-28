# SPDX-License-Identifier: GPL-2.0-or-later
"""docs/multiboot.md names every setting that `receiver` does not have."""

from pathlib import Path

from dvb_testfarm.modules.multiboot import MultibootReceiver
from dvb_testfarm.places.receiver import ReceiverPlace

DOCS = (Path(__file__).resolve().parents[2] / "docs/multiboot.md").read_text(encoding="utf-8")


def test_every_setting_is_explained():
    own = MultibootReceiver.settings.keys() - ReceiverPlace.settings.keys()
    assert own
    assert [name for name in own if f"\n| `{name}` |" not in DOCS] == []
