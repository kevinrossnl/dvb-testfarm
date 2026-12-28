# SPDX-License-Identifier: GPL-2.0-or-later
"""docs/si.md names everything that somebody can write in dish.yaml, and its examples work."""

import re
from pathlib import Path

import pytest
import yaml

from dvb_testfarm import si
from dvb_testfarm.modules import dish

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / "docs/si.md").read_text(encoding="utf-8")


def test_every_field_is_explained():
    satellite = ("port", "second_port", *dish.TURNS)
    motor = ("home", "degrees_per_second", "check", "settle", "limit", "latitude", "longitude")
    names = [
        *(f"lnb.{name}" for name in dish.UNIVERSAL),
        *(f"motor.{name}" for name in motor),
        *satellite,
    ]
    assert [name for name in names if f"\n| `{name}` |" not in TEXT] == []
    # The list above is the whole list: anything else is refused.
    with pytest.raises(dish.LayoutError, match=f"known: {', '.join(motor)}$"):
        dish.Layout({"motor": {"x": 1}, "satellites": {"10.0E": {}}})
    with pytest.raises(dish.LayoutError, match=f"known: {', '.join(satellite)}$"):
        dish.Layout({"satellites": {"10.0E": {"x": 1}}})


def test_the_action_is_explained():
    assert f"`{dish.ACTION}` in `forbidden`" in TEXT


def test_every_descriptions_in_it_is_right():
    blocks = re.findall(r"```yaml\n(.*?)```", TEXT, re.DOTALL)
    assert len(blocks) >= 2
    for block in blocks:
        dish.Layout(yaml.safe_load(block))


def test_every_name_is_there():
    names = re.findall(r"`si\.(\w+)", TEXT)
    assert names
    assert [name for name in names if not hasattr(si, name)] == []
