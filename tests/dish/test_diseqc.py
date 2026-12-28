# SPDX-License-Identifier: GPL-2.0-or-later
"""The commands, byte for byte."""

import pytest

from dvb_testfarm.modules import diseqc


@pytest.mark.parametrize(
    ("port", "high_voltage", "high_band", "command"),
    [
        (1, False, False, "e01038f0"),
        (1, True, True, "e01038f3"),
        (3, True, False, "e01038fa"),
        (4, False, True, "e01038fd"),
    ],
)
def test_switch_with_four_inputs(port, high_voltage, high_band, command):
    assert diseqc.switch(port, high_voltage, high_band).hex() == command


def test_switch_with_sixteen_inputs():
    assert diseqc.second_switch(1).hex() == "e01039f0"
    assert diseqc.second_switch(16).hex() == "e01039ff"


@pytest.mark.parametrize("port", [0, 5, True, "1"])
def test_no_such_input(port):
    with pytest.raises(ValueError, match="1 to 4"):
        diseqc.switch(port, False, False)


def test_stored_position():
    assert diseqc.go_to_stored(12).hex() == "e0316b0c"
    with pytest.raises(ValueError, match="1 to 255"):
        diseqc.go_to_stored(0)


@pytest.mark.parametrize(
    ("angle", "command"),
    [
        (0, "e0316ee000"),
        (14.3, "e0316ee0e5"),
        (-14.3, "e0316ed0e5"),
        (35.95, "e0316ee240"),  # 36.0, so no 35 with ten tenths
        (-0.04, "e0316ee000"),
    ],
)
def test_angle(angle, command):
    assert diseqc.go_to_angle(angle).hex() == command


def test_an_angle_that_no_motor_has():
    with pytest.raises(ValueError, match="80"):
        diseqc.go_to_angle(81)


def test_angle_for_a_satellite():
    assert diseqc.motor_angle(50, 0, 0) == 0
    assert diseqc.motor_angle(0, 0, 10) == pytest.approx(11.77, abs=0.01)
    assert diseqc.motor_angle(50, 10, 0) == pytest.approx(-11.07, abs=0.01)
    assert diseqc.motor_angle(50, 179, -179) == pytest.approx(2.21, abs=0.01)


def test_south_of_the_equator_the_motor_faces_north():
    """East is then on its other side."""
    assert diseqc.motor_angle(-50, 0, 10) == pytest.approx(-11.07, abs=0.01)


def test_a_satellite_below_the_horizon():
    with pytest.raises(ValueError, match="below the horizon"):
        diseqc.motor_angle(50, 0, 100)
