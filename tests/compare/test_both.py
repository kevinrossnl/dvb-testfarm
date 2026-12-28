# SPDX-License-Identifier: GPL-2.0-or-later
"""A replay shows pictures and measurements of both versions together."""

import re

import pytest

from .conftest import answer

BEFORE, AFTER = "1" * 40, "2" * 40
TEST = f"""
import io
from PIL import Image

def test_it(dut, both):
    repaired = dut.python("result = commit == {AFTER!r}")
    data = io.BytesIO()
    Image.new("RGB", (4, 2), "white" if repaired else "black").save(data, "png")
    found = both.picture("the menu", data.getvalue(), area=(0, 0, 2, 2))
    both.measure("open the menu", [0.1, 0.12] if repaired else [0.5, 0.6], "s")
    print("COUNT", found and found.count, both.version)
    assert repaired
"""


def test_in_a_replay(pc):
    result = pc.replay(TEST, "--dut-report=out", "-s")

    assert result.ret == 0
    result.stdout.fnmatch_lines(["*COUNT None before*", "*COUNT 4 after*", "PROVEN*"])
    report = (pc.path / "out/report.html").read_text()
    assert "the menu: 4 of 4 pixels differ (100.00%)" in report
    labels = [report.index(f">{label}<") for label in ("before", "after", "difference")]
    assert labels == sorted(labels)
    public = (pc.path / "out/public.html").read_text()
    assert re.search(r"open the menu.*0\.55.*0\.11", public, re.DOTALL)
    assert "data:image" not in public


def test_without_a_replay(pc):
    result = pc.run(TEST.replace("assert repaired", ""), "--dut-report=out", "-s")

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["*COUNT None None*"])
    assert "the menu" in (pc.path / "out/report.html").read_text()


def test_the_command_in_the_report_asks_for_the_same(pc):
    pc.plugin_commits({"2222222^": BEFORE, "2222222": AFTER})
    test = "def test_it(dut): assert 0"

    pc.replay(test, "--dut-report=out", commit="openwebif.commit=2222222")

    command = "python -m dvb_testfarm.replay openwebif.commit=2222222 "
    assert command in (pc.path / "out/report.html").read_text()


FAULT = f'def test_it(dut): assert dut.python("result = commit == {AFTER!r}")'


def test_from_where_a_branch_began(pc):
    pc.commits({"1111111": answer(BEFORE), "2222222": answer(AFTER)})

    result = pc.replay(FAULT, commit="1111111..2222222")

    assert result.ret == 0
    result.stdout.fnmatch_lines(["Replay of 1111111..2222222", "PROVEN*"])


def test_another_version_before_is_no_proof(pc):
    pc.commits({"1111111": answer("3" * 40), "2222222": answer(AFTER)})

    result = pc.replay(FAULT, commit="1111111..2222222")

    assert result.ret == 1
    result.stdout.fnmatch_lines(["NOT PROVEN  *ran on another commit"])


@pytest.mark.parametrize("commit", ["1111111...2222222", "..2222222", "1111111.."])
def test_mistakes(pc, commit):
    assert pc.replay(FAULT, commit=commit).ret == pytest.ExitCode.USAGE_ERROR
