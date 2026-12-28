# SPDX-License-Identifier: GPL-2.0-or-later
"""docs/capture.md names the limits, states and options as they are."""

import re
from pathlib import Path

import pytest

from dvb_testfarm.modules import capture, hdmiswitch

TEXT = (Path(__file__).resolve().parents[2] / "docs/capture.md").read_text(encoding="utf-8")
WORDS = " ".join(TEXT.split())


def test_every_state_is_explained():
    assert [state for state in capture.State if f"\n| `{state}` |" not in TEXT] == []


def test_the_limits():
    for text in (
        f"differ by no more than {capture.EVEN}, and none is brighter than {capture.BLACK}",
        f"has a roughness of {capture.ROUGH} or more",
        f"At {capture.BLOCKY:.0%} or more of the places where blocks meet",
        f"and {capture.ON_GRID} times as many as elsewhere",
        f"at least {capture.MOVING_BEFORE} times, and then not for {capture.FROZEN_AFTER} seconds",
        "{}x{} tiles".format(*capture.TILES),
        f"differs by more than {capture.CHANGED}, and two changed tiles",
        f"when {capture.DIFFERENT} tiles or more differ by more than {capture.TOLERANCE}",
        f"or {capture.ADDED[1]} levels",
        f"a border up to {capture.MARGIN:.0%}",
        f"Deleted after {capture.KEEP} hours",
    ):
        assert text in WORDS
    assert capture.MOVED == 2


def test_the_actions():
    assert f"add `{capture.ACTION}` to `forbidden`" in WORDS
    assert f"add `{hdmiswitch.ACTION}` to `forbidden`" in WORDS


@pytest.mark.parametrize("command", ["", "try", "compare", "clean"])
def test_the_commands(command, capsys):
    with pytest.raises(SystemExit):
        capture.main([*filter(None, [command]), "--help"])
    usage = capsys.readouterr().out
    known = set(re.findall(r"--[a-z-]+", usage))
    used = {
        "": {"--folder", "--keep-hours"},
        "try": {"--count", "--every", "--user", "--ca-file"},
        "compare": {"--user", "--ca-file"},
        "clean": set(),
    }[command]
    assert used <= known
    assert all(option in TEXT for option in used)
