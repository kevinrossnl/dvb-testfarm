# SPDX-License-Identifier: GPL-2.0-or-later
"""docs/endurance.md names what a round returns, and its examples are Python."""

import ast
import dataclasses
import re
from pathlib import Path

from dvb_testfarm.monkey import Round

DOCS = (Path(__file__).resolve().parents[2] / "docs/endurance.md").read_text(encoding="utf-8")
DETAILS = {"seed", "seconds", "pressed", "skipped", "number", "first", "restarts", "last", "end"}


def test_the_result_is_explained():
    names = {field.name for field in dataclasses.fields(Round)} - DETAILS | {"growth"}

    assert [name for name in sorted(names) if f"\n| `{name}` |" not in DOCS] == []


def test_the_examples_are_python():
    examples = re.findall(r"```python\n(.*?)```", DOCS, re.DOTALL)

    assert len(examples) == 3
    for example in examples:
        ast.parse(example)
