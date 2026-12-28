# SPDX-License-Identifier: GPL-2.0-or-later
"""Counting over rounds, and what earlier rounds showed."""

from dvb_testfarm.report import history
from dvb_testfarm.report.cases import Case


def rounds(path, *outcomes, **parts):
    """Write rounds with one test each and return the case of the last one, with counts."""
    for outcome in outcomes:
        number = len(path.read_text().splitlines()) if path.exists() else 0
        case = Case(test="test_menu", outcome=outcome, **parts)
        history.add(path, f"round {number}", f"2026-01-01 00:{number:02} UTC", [case])
    entries, _ = history.read(path)
    history.add_counts([case], entries, entries[-1]["round"])
    return case


def test_failed_in_3_of_45_rounds(tmp_path):
    outcomes = ["passed"] * 20 + ["failed"] * 2 + ["passed"] * 22 + ["failed"]

    case = rounds(tmp_path / "history", *outcomes)

    assert case.counts == "failed in 3 of 45 rounds; the time before: passed"


def test_a_round_without_a_result_does_not_count(tmp_path):
    case = rounds(tmp_path / "history", "failed", "no result", "skipped", "failed")

    assert case.counts.startswith("failed in 2 of 2 rounds; no result in 1 of 4")


def test_the_version_is_counted_apart(tmp_path):
    rounds(tmp_path / "history", "failed", "failed", commit="aaaaaaa")
    case = rounds(tmp_path / "history", "passed", "passed", commit="bbbbbbb")

    assert case.counts == "failed in 2 of 4 rounds; with this version: failed in 0 of 2 rounds"


def test_one_round_is_nothing_to_count(tmp_path):
    assert rounds(tmp_path / "history", "failed").counts == ""


def test_a_line_that_was_cut_off_costs_only_itself(tmp_path):
    path = tmp_path / "history"
    rounds(path, "failed")
    with path.open("a") as file:
        file.write('{"round": "cut')

    case = rounds(path, "failed")

    assert case.counts == "failed in 2 of 2 rounds"
    assert history.read(path)[1] == 1


def test_earlier_evidence_shows_its_age(tmp_path):
    path = tmp_path / "history"
    rounds(path, "passed", "failed", kind="receiver", model="Example 4K", commit="aaaaaaa")
    rounds(path, "passed", kind="image", commit="bbbbbbb")
    rounds(path, "passed", kind="pc", commit="bbbbbbb")
    entries, _ = history.read(path)

    found = history.earlier(entries, entries[-1]["round"])

    assert [(one["kind"], one["outcome"], one["old"]) for one in found] == [
        ("image", "passed", False),
        ("receiver", "failed", True),
    ]


def test_with_pytest(farm):
    test = "def test_it(): assert {}\n"
    for passes in (1, 0, 0):
        result = farm.run(test.format(passes), "--dut-history=all/history", "--dut-report=out")

    assert "failed in 2 of 3 rounds" in (farm.path / "out/report.html").read_text()
    assert result.ret == 1
