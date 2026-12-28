# SPDX-License-Identifier: GPL-2.0-or-later
"""The example in the documentation is the one that is tested."""

import re
import shutil
from pathlib import Path

import yaml
from pc.conftest import BUILD

from dvb_testfarm.own_plugin import OwnPlugin

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples/plugin"
GUIDE = (ROOT / "docs/your-plugin.md").read_text(encoding="utf-8")


def test_the_example_is_in_the_text():
    devices, test = (
        re.search(rf"```{language}\n(.*?)```", GUIDE, re.DOTALL)[1]
        for language in ("yaml", "python")
    )

    assert devices == (EXAMPLE / "devices.yaml").read_text(encoding="utf-8")
    licence, _, source = (
        (EXAMPLE / "tests/test_room.py").read_text(encoding="utf-8").partition("\n")
    )
    assert licence.startswith("# SPDX")
    assert test == source


def test_every_setting_is_explained():
    assert [name for name in OwnPlugin.settings if f"\n| `{name}` |" not in GUIDE] == []


def test_the_example_can_be_read(pc):
    """As in the text: in the folder of the plugin, with paths that begin there."""
    shutil.copytree(EXAMPLE / "src", pc.path / "src")
    devices = yaml.safe_load((EXAMPLE / "devices.yaml").read_text())["devices"]
    devices["desk"]["settings"] |= {"builds": [BUILD], "name": "example"}
    pc.devices(**devices)

    result = pc.run(
        """
def test_it(dut):
    path = "usr/lib/enigma2/python/Plugins/Extensions/Room/plugin.py"
    assert "def in_words" in dut.run(["cat", path]).stdout
"""
    )

    result.assert_outcomes(passed=1)
