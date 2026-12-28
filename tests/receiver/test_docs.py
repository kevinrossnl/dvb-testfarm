# SPDX-License-Identifier: GPL-2.0-or-later
"""docs/receiver.md names every setting and every change that is expected."""

from pathlib import Path

from dvb_testfarm.places.receiver import ReceiverPlace
from dvb_testfarm.systems.enigma2 import Enigma2
from dvb_testfarm.undo import BY_ITSELF

ROOT = Path(__file__).resolve().parents[2]
DOCS = (ROOT / "docs/receiver.md").read_text(encoding="utf-8")


def test_every_setting_is_explained():
    settings = {**ReceiverPlace.settings, **Enigma2.settings}
    assert [name for name in settings if f"\n| `{name}` |" not in DOCS] == []


def test_every_expected_change_is_explained():
    assert [name for name, why in Enigma2.expected if f"\n| `{name}` | {why} |" not in DOCS] == []


def test_every_change_by_itself_is_explained():
    for names, why in (*BY_ITSELF, *Enigma2.by_itself):
        assert why in DOCS
        assert [name for name in names if f"`{name}`" not in DOCS] == []


def test_the_example_fits_this_kind_of_place():
    from dvb_testfarm.config import load_config
    from dvb_testfarm.places.base import build_place
    from dvb_testfarm.secrets import SecretStore

    devices = load_config(ROOT / "examples/devices.yaml").devices
    receivers = [device for device in devices if device.kind == "receiver"]
    assert receivers
    for device in receivers:
        build_place(device, ReceiverPlace, SecretStore({}))
