# SPDX-License-Identifier: GPL-2.0-or-later
"""What is connected to a receiver stands in devices.yaml, and a test can ask for it."""

import json

import pytest

from dvb_testfarm.config import ConfigError, parse_config
from dvb_testfarm.needs import Need


def devices(**signals):
    properties = {f"signal.{name}": value for name, value in signals.items()}
    return {"devices": {"tv": {"kind": "receiver", "properties": properties}}}


@pytest.mark.parametrize(
    "signals",
    [
        {"satellite": "19.2E"},
        {"satellite": ["19.2E", "0.8W"], "switch": ["diseqc-1.0"]},
        {"cable": True},
        {"antenna": ["dvb-t", "dvb-t2"]},
        {"satellite": False, "cable": False, "antenna": False, "switch": False},
    ],
)
def test_what_can_be_written(signals):
    (device,) = parse_config(devices(**signals)).devices
    assert device.properties == {f"signal.{name}": value for name, value in signals.items()}


@pytest.mark.parametrize(
    ("signals", "why"),
    [
        (
            {"satelite": "19.2E"},
            r"properties\.signal\.satelite: unknown signal; known: signal\.sat",
        ),
        ({"satellite": 19.2}, "must be a position such as 19.2E"),
        ({"satellite": True}, "must be a position"),
        ({"satellite": "190.0E"}, "must be a position"),
        ({"satellite": []}, "must be a position"),
        ({"cable": "yes"}, "must be true or false"),
        ({"antenna": ["dvb-t3"]}, "must be one or more of dvb-t, dvb-t2"),
        ({"switch": True}, "must be one or more of 22khz"),
    ],
)
def test_a_mistake_is_not_a_missing_signal(signals, why):
    """Otherwise its tests would be skipped, and nobody would know why."""
    with pytest.raises(ConfigError, match=why):
        parse_config(devices(**signals))


@pytest.mark.parametrize(
    ("need", "fits"),
    [
        ("signal.satellite=19.2E", True),
        ("signal.satellite=28.2E", False),
        ("signal.satellite", True),
        ("signal.antenna=dvb-t2", False),
        ("signal.antenna=dvb-t", True),
        ("signal.cable", False),
        ("signal.switch=motor", False),
    ],
)
def test_need(need, fits):
    (device,) = parse_config(devices(satellite=["19.2E"], antenna="dvb-t", cable=False)).devices
    assert Need.parse(need).fits(device.properties) is fits


def test_without_the_signal_the_test_is_skipped(receivers, device, pytester):
    """Nothing is asked of the receiver for it."""
    with_signal = device("192.0.2.10", properties={"tuners": 1, "signal.satellite": "19.2E"})
    without = device("192.0.2.11", properties={"tuners": 1})
    write_devices(pytester, first=without, second=with_signal)
    pytester.makepyfile(
        """
import pytest

@pytest.mark.dut("tuners>=1", "signal.satellite=19.2E", impact="safe")
def test_satellite(dut):
    assert dut.device.name == "second"

@pytest.mark.dut("tuners>=1", "signal.antenna=dvb-t2", impact="safe")
def test_antenna(dut):
    pass
"""
    )
    result = pytester.runpytest_subprocess("-rs")

    result.assert_outcomes(passed=1, skipped=1)
    result.stdout.fnmatch_lines(
        ["*first: does not offer signal.antenna=dvb-t2; second: does not offer signal.antenna*"]
    )
    assert receivers["192.0.2.11"].calls == []


def write_devices(pytester, **found):
    (pytester.path / "devices.yaml").write_text(json.dumps({"devices": found}))
