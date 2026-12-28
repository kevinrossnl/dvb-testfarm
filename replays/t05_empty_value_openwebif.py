# SPDX-License-Identifier: GPL-2.0-or-later
"""A setting that cannot be made empty in OpenWebif.

    python -m dvb_testfarm.replay openwebif.commit=14d72bec \
        replays/t05_empty_value_openwebif.py \
        --dut-config replays/devices.yaml --dut-impact=reversible

OpenWebif, commit 14d72bec. Some settings have an empty text as one of the
choices, for example for "No". OpenWebif took an empty value for "no value
given", answered that it failed, and left the setting as it was.

Tested here is the server: what OpenWebif does with a request. The same commit
changes JavaScript as well, and that is NOT tested, because it takes a browser:
the page sent a `+` in a value without encoding it, so that it arrived as a
space. The control shows that the server never had that problem: a `+` that is
sent well was saved before the commit too.
"""

import pytest

from dvb_testfarm.connect.openwebif import OpenWebif
from dvb_testfarm.replay import control

COVERS = ["plugin/controllers/*"]  # of OpenWebif
pytestmark = [
    pytest.mark.dut(
        "enigma2.python", "openwebif", "enigma2.commit=2801f1a328af", impact="reversible"
    ),
    # The first one is for now, the second one is for after a restart as well.
    pytest.mark.parametrize("request_name", ["updateconfig", "saveconfig"]),
]

# Whether the weekday is in a date: "" is no, "%A" is the default.
WEEKDAY = "config.usage.date.dayFormat"
# The order of day, month and year. All of its choices have a "+".
ORDER = "config.usage.date.layout"


def value(dut, setting):
    return dut.python(f"from Components.config import config; result = {setting}.value")


def test_empty_value(dut, request_name):
    assert value(dut, WEEKDAY) == "%A"

    answer = OpenWebif(dut).post(f"/api/{request_name}", key=WEEKDAY, value="")

    assert answer.status == 200
    assert (answer.json()["result"], value(dut, WEEKDAY)) == (True, ""), (
        f'{request_name} with an empty value: OpenWebif did not set {WEEKDAY} to ""'
    )


@control
def test_value_with_a_plus(dut, request_name):
    new = "%A+%Y=%m#%d"
    assert value(dut, ORDER) != new

    answer = OpenWebif(dut).post(f"/api/{request_name}", key=ORDER, value=new)

    assert (answer.json()["result"], value(dut, ORDER)) == (True, new)


@control
def test_no_value(dut, request_name):
    answer = OpenWebif(dut).post(f"/api/{request_name}", key=WEEKDAY)

    assert (answer.json()["result"], value(dut, WEEKDAY)) == (False, "%A")
