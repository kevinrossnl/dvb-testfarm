# SPDX-License-Identifier: GPL-2.0-or-later
"""The client systems: the software that a device runs, such as enigma2.

docs/your-system.md explains how to add one.
"""

from .base import DEFAULT, GROUP, ProgramError, ProgramGone, System

__all__ = ["DEFAULT", "GROUP", "ProgramError", "ProgramGone", "System"]
