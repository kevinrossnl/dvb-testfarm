# SPDX-License-Identifier: GPL-2.0-or-later
"""The program that runs inside the container, to test it without one."""

import importlib.util
from pathlib import Path

import pytest

RECIPE = Path(__file__).resolve().parents[2] / "docker/flash"


@pytest.fixture(scope="session")
def inside():
    spec = importlib.util.spec_from_file_location("inside_flash", RECIPE / "flash.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
