# SPDX-License-Identifier: GPL-2.0-or-later
"""docs/report.md names every option, file and field."""

import re
from pathlib import Path

from dvb_testfarm.report import evidence
from dvb_testfarm.report.known import OPTIONAL, REQUIRED
from dvb_testfarm.report.plugin import FILES

ROOT = Path(__file__).resolve().parents[2]
DOCS = (ROOT / "docs/report.md").read_text(encoding="utf-8")


def test_everything_is_explained():
    source = (ROOT / "src/dvb_testfarm/report/plugin.py").read_text(encoding="utf-8")
    options = re.findall(r'"(--dut[a-z-]*)",', source)

    assert len(options) == 4
    assert [option for option in options if f"\n| `{option} " not in DOCS] == []
    assert [name for name in (*FILES, *REQUIRED, *OPTIONAL) if f"`{name}`" not in DOCS] == []


def test_the_example_works(monkeypatch):
    monkeypatch.setattr(evidence, "RECORDER", evidence.Recorder())
    evidence.RECORDER.begin()
    example = re.search(r"```python\n(.*?)```", DOCS, re.DOTALL)[1]
    from .test_evidence import png

    exec(example, {"png": png(), "text": "a text"})

    assert len(evidence.RECORDER.end()) == 6
