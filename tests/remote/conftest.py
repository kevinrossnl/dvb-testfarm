# SPDX-License-Identifier: GPL-2.0-or-later
"""The project with fake places, borrowed from the tests of the core."""

import importlib.util
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1] / "core/conftest.py"


@pytest.fixture
def farm(pytester):
    spec = importlib.util.spec_from_file_location("core_conftest", CORE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Farm(pytester)
