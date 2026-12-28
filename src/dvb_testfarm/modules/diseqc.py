# SPDX-License-Identifier: GPL-2.0-or-later
"""The commands for what is between a tuner and a dish: switches and a motor.

DiSEqC goes over the antenna cable, in one direction here: nothing says whether a command
arrived. So `dish.py` looks at what is received afterwards.

Left out on purpose are the commands that store a position or a limit in a motor, or that let
it turn without an end. They change something that nobody can read back.
"""

import math

EARTH, ORBIT = 6378.14, 42164.17  # km, from the centre of the earth
FARTHEST = 80  # degrees; no motor turns further


def number(value, most, what):
    if type(value) is not int or not 1 <= value <= most:
        raise ValueError(f"{what} must be 1 to {most}")
    return value


def switch(port, high_voltage, high_band):
    """Choose one of four inputs (DiSEqC 1.0), and which part of the signal."""
    number(port, 4, "the input of a switch")
    choice = 0xF0 | (port - 1) << 2 | bool(high_voltage) << 1 | bool(high_band)
    return bytes((0xE0, 0x10, 0x38, choice))


def second_switch(port):
    """Choose one of sixteen inputs (DiSEqC 1.1)."""
    return bytes((0xE0, 0x10, 0x39, 0xF0 | number(port, 16, "the input of a second switch") - 1))


def go_to_stored(position):
    """Turn to a position that is stored in the motor."""
    return bytes((0xE0, 0x31, 0x6B, number(position, 255, "a stored position")))


def go_to_angle(angle):
    """Turn to an angle in degrees from the middle; above 0 is east, seen from the north."""
    if not abs(angle) <= FARTHEST:
        raise ValueError(f"a motor turns at most {FARTHEST} degrees")
    whole, tenth = divmod(round(abs(angle) * 10), 10)
    way = 0xD000 if angle < 0 and (whole or tenth) else 0xE000
    value = way | whole << 4 | round(tenth * 1.6)  # in sixteenths of a degree
    return bytes((0xE0, 0x31, 0x6E, value >> 8, value & 0xFF))


def motor_angle(latitude, longitude, position):
    """Return the angle for a satellite, all in degrees; north and east are above 0.

    The motor turns around a line that is parallel to the axis of the earth. In the
    middle it points south, and south of the equator it points north.
    """
    away = math.radians(position - longitude)
    height = math.cos(math.radians(latitude))
    if height * math.cos(away) <= EARTH / ORBIT:
        raise ValueError("this satellite is below the horizon")
    angle = math.degrees(
        math.atan2(ORBIT * math.sin(away), ORBIT * math.cos(away) - EARTH * height)
    )
    return -angle if latitude < 0 else angle
