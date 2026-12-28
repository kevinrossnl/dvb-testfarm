# SPDX-License-Identifier: GPL-2.0-or-later
"""Open screens of enigma2, press keys and read them. docs/screens.md explains it."""

from .control import Screen, Screens, View, WrongScreen
from .descriptions import Description
from .more import Line

__all__ = ["Description", "Line", "Screen", "Screens", "View", "WrongScreen"]
