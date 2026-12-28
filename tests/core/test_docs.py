# SPDX-License-Identifier: GPL-2.0-or-later
"""The documentation names every field, option and reason."""

import re
from pathlib import Path

from dvb_testfarm.config import DEVICE_FIELDS
from dvb_testfarm.outcome import Outcome, Reason

DOCS = Path(__file__).resolve().parents[2] / "docs"
CONFIGURATION = (DOCS / "configuration.md").read_text(encoding="utf-8")
WRITING = (DOCS / "writing-tests.md").read_text(encoding="utf-8")


def test_every_field_is_explained():
    assert [name for name in DEVICE_FIELDS if f"\n| `{name}` |" not in CONFIGURATION] == []


def test_every_option_is_explained():
    source = (DOCS.parent / "src/dvb_testfarm/plugin.py").read_text(encoding="utf-8")
    options = set(re.findall(r'"(--dut[a-z-]*)"', source))

    assert options
    assert [option for option in options if f"\n| `{option} " not in CONFIGURATION] == []


def test_every_outcome_and_reason_is_explained():
    assert [outcome for outcome in Outcome if f"\n| {outcome} |" not in WRITING] == []
    assert [reason for reason in Reason if f"`{reason}`" not in WRITING.replace("\n", " ")] == []
