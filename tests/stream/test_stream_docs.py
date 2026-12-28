# SPDX-License-Identifier: GPL-2.0-or-later
"""The documentation names what a test can do with the tuners."""

import inspect
from pathlib import Path

from dvb_testfarm.modules.stream import PretendTuner

DOCS = Path(__file__).resolve().parents[2] / "docs"


def test_every_call_is_explained():
    text = (DOCS / "stream.md").read_text(encoding="utf-8")
    calls = [name for name, _ in inspect.getmembers(PretendTuner, inspect.isfunction)]

    missing = [
        name for name in calls if name[0] != "_" and name != "ask" and f"`{name}(" not in text
    ]
    assert missing == []
