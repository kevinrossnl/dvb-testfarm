# SPDX-License-Identifier: GPL-2.0-or-later
"""The docker that only pretends, of the services."""

import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parents[1] / "services/conftest.py"
spec = importlib.util.spec_from_file_location("services_conftest", HERE)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
docker = module.docker
