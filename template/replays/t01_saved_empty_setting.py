# SPDX-License-Identifier: GPL-2.0-or-later
"""A setting that was saved as empty, and is put back to its default.

    python -m dvb_testfarm.replay 102bb5737b replays/t01_saved_empty_setting.py \
        --dut-config replays/devices.yaml

openATV enigma2, commit 102bb5737b. A setting can have an empty text as its
value, for example for "off". enigma2 took a saved empty text for "never saved"
and compared with the default. Putting such a setting back to its default then
did not count as a change. The screens that save only what changed skipped it,
and after a restart the setting was empty again.
"""

import json

import pytest

from dvb_testfarm.replay import control

COVERS = ["lib/python/Components/config.py"]
pytestmark = pytest.mark.dut("enigma2.python", impact="safe")

# A setting with "on" as its default, read from a settings file and then changed
# by the user. Nothing is written: the setting belongs to this test only.
CHANGE = """
from Components.config import ConfigSelection

setting = ConfigSelection(default="on", choices=[("", "off"), ("on", "on"), ("auto", "auto")])
setting.saved_value = SAVED
setting.load()
loaded, before = setting.value, setting.isChanged()
setting.value = "on"
result = {"loaded": loaded, "changed at first": before, "changed after": setting.isChanged()}
"""


def put_back_to_default(dut, saved):
    return dut.python(CHANGE.replace("SAVED", json.dumps(saved)))


def test_empty_value(dut):
    found = put_back_to_default(dut, saved="")

    assert found["loaded"] == ""  # the setting itself is read well, in both versions
    assert found["changed after"], (
        'saved as "" and put back to its default "on", but enigma2 says that nothing changed'
    )
    assert not found["changed at first"], 'saved as "" and still "", but enigma2 sees a change'


@control
def test_ordinary_value(dut):
    found = put_back_to_default(dut, saved="auto")

    assert found == {"loaded": "auto", "changed at first": False, "changed after": True}
