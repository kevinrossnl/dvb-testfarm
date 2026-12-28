# SPDX-License-Identifier: GPL-2.0-or-later
"""What somebody writes about a dish, and what is wrong with it."""

from pathlib import Path

import pytest
import yaml

from dvb_testfarm.modules.dish import Layout, LayoutError

ROOT = Path(__file__).resolve().parents[2]
CHECK = {
    **{"frequency": 11000000, "polarisation": "h", "symbol_rate": 22000000},
    **{"network": 9, "transport": 7},
}
MOTOR = {"home": "10.0E", "degrees_per_second": 1.5, "check": CHECK}


def test_only_a_switch():
    layout = Layout({"satellites": {"10.0E": {"port": 1}, "20.0W": {"port": 2, "second_port": 9}}})
    assert list(layout.satellites) == ["10.0E", "20.0W"]
    assert layout.motor is None
    assert layout.lnb == {"low": 9750, "high": 10600, "above": 11700}


def test_one_satellite_without_anything_between():
    assert Layout({"satellites": {"10.0E": None}}).satellites == {"10.0E": {}}


def test_three_ways_to_turn():
    layout = Layout(
        {
            "motor": {**MOTOR, "latitude": 50, "longitude": 0},
            "satellites": {
                "10.0E": {"stored": 1},
                "20.0E": {"angle": -5.5},
                "0.0E": {"calculated": True},
            },
        }
    )
    assert [layout.turn(name).hex() for name in layout.satellites] == [
        "e0316b01",
        "e0316ed058",
        "e0316ee000",
    ]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"satellites": {}}, "satellites: must name at least one"),
        ({"satellites": {"Astra": {}}}, "satellites.Astra: must be a position such as 19.2E"),
        ({"satellites": {"10.0E": {"prot": 1}}}, "satellites.10.0E.prot: unknown"),
        ({"satellites": {"10.0E": {"port": 5}}}, "satellites.10.0E.port: must be 1 to 4"),
        ({"satellites": {"10.0E": {"stored": 1, "angle": 2}}}, "10.0E: only one of"),
        ({"satellites": {"10.0E": {"calculated": True}}}, "needs motor.latitude and motor.long"),
        (
            {"satellites": {"10.0E": {"angle": 70}}},
            "satellites.10.0E: turns more than motor.limit, 65",
        ),
        ({"satellites": {"10.0E": {}}}, "satellites.10.0E: does not say how to turn there"),
        ({"motor": None}, "satellites.10.0E: turns, but there is no motor"),
        ({"motor": {**MOTOR, "home": "5.0E"}}, "motor.home: must be one of the satellites"),
        ({"motor": {"home": "10.0E"}}, "motor.degrees_per_second: is missing"),
        ({"motor": {**MOTOR, "degrees_per_second": 0}}, "motor.degrees_per_second: must be more"),
        ({"motor": {**MOTOR, "check": {"frequency": 1}}}, "motor.check.polarisation: is missing"),
        ({"motor": {**MOTOR, "limit": 100}}, "motor.limit: must be 1 to 80"),
        ({"lnb": {"low": "x"}}, "lnb.low: must be a number"),
        ({"extra": 1}, "extra: unknown"),
    ],
)
def test_mistakes(change, message):
    right = {"motor": MOTOR, "satellites": {"10.0E": {"stored": 1}}}
    Layout(right)
    with pytest.raises(LayoutError, match=message):
        Layout({**right, **change})


def test_the_location_is_not_in_a_message():
    with pytest.raises(LayoutError) as caught:
        Layout(
            {
                "motor": {**MOTOR, "latitude": 12.3456, "longitude": "78.9012x"},
                "satellites": {"10.0E": {"calculated": True}},
            }
        )
    assert "78.9" not in str(caught.value)
    assert "12.3" not in str(caught.value)


def test_from_a_file(tmp_path):
    path = tmp_path / "dish.yaml"
    path.write_text(yaml.safe_dump({"satellites": {"10.0E": {"port": 1}}}))
    assert list(Layout.read(path).satellites) == ["10.0E"]
    path.write_text("satellites: [")
    with pytest.raises(LayoutError, match="is not YAML"):
        Layout.read(path)


def test_the_example():
    assert Layout.read(ROOT / "examples/dish.yaml").motor["home"]


def test_how_long_turning_takes():
    layout = Layout(
        {
            "motor": {**MOTOR, "settle": 2},
            "satellites": {
                "10.0E": {"angle": 10},
                "5.0W": {"angle": -5},
                "40.0E": {"stored": 1},
            },
        }
    )
    assert layout.seconds("10.0E", "5.0W") == pytest.approx(15 * 1.2 / 1.5 + 2)
    assert layout.seconds(None, "5.0W") == pytest.approx(45 * 1.2 / 1.5 + 2)  # as from the farthest
