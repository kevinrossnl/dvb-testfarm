# SPDX-License-Identifier: GPL-2.0-or-later
"""A known deviation does not make a round fail; anything new does."""

import json

import pytest

from dvb_testfarm.report.known import read_known

LINK = "https://github.com/example/project/issues/12"

TESTS = """
def test_fine(): pass
def test_menu(): raise KeyError("name")
"""


def known(farm, *entries):
    (farm.path / "known.yaml").write_text(json.dumps(entries))
    return "--dut-known=known.yaml"


def entry(**parts):
    return {"test": "*::test_menu", "message": "KeyError: 'name'*", "reference": LINK} | parts


def test_known_deviation_does_not_make_the_round_fail(farm):
    result = farm.run(TESTS, known(farm, entry()), "--dut-report=out")

    assert result.ret == 0
    result.stdout.fnmatch_lines([f"known: *::test_menu: {LINK}", "1 known deviation, no new*"])
    page = (farm.path / "out/report.html").read_text()
    assert "<h1>No new failures</h1>" in page
    assert f'<a href="{LINK}"' in page
    assert 'class="test known"' in page


@pytest.mark.parametrize(
    ("change", "test"),
    [
        ({}, 'def test_other(): raise KeyError("name")'),  # another test
        ({"message": "IndexError*"}, ""),  # another failure of the same test
        ({"model": "Another*"}, ""),  # known somewhere else only
        # the known failure, and a new one while cleaning up
        ({}, "@pytest.fixture(autouse=True)\ndef broken():\n    yield\n    raise OSError('new')"),
        ({}, "@pytest.mark.dut()\ndef test_lost(dut): dut.lose_connection()"),  # no result
    ],
    ids=["test", "message", "model", "cleanup", "no result"],
)
def test_something_new_does(farm, change, test):
    farm.device("desk")

    result = farm.run(f"{TESTS}\n{test}\n", known(farm, entry(**change)), "--dut-report=out")

    assert result.ret == 1
    assert "<h1>No new failures</h1>" not in (farm.path / "out/report.html").read_text()


def test_stopping_at_the_known_failure_is_not_a_success(farm):
    result = farm.run(TESTS + "def test_z(): assert 0\n", known(farm, entry()), "-x")

    assert result.ret == 1


def test_says_when_the_deviation_is_gone(farm):
    result = farm.run("def test_menu(): pass\n", known(farm, entry()))

    assert result.ret == 0
    result.stdout.fnmatch_lines([f"passes now, so it can leave the list: *::test_menu: {LINK}"])


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a: 1", "must be a list"),
        ("- test: a\n  message: b", r"\[0\].reference: is missing"),
        ("- {test: a, message: b, reference: ''}", r"\[0\].reference: must be text"),
        ("- {test: a, message: '*', reference: c}", "fits every failure"),
        ("- {test: a, message: b, reference: c, place: d}", "unknown field"),
        ("- test: a\n  test: b", "line 2: this is not valid YAML"),
    ],
)
def test_a_mistake_in_the_list(tmp_path, text, message):
    path = tmp_path / "known.yaml"
    path.write_text(text)

    with pytest.raises(pytest.UsageError, match=message):
        read_known(path)


def test_an_empty_list_is_fine(tmp_path):
    (tmp_path / "known.yaml").write_text("# nothing yet\n")

    assert read_known(tmp_path / "known.yaml") == []


def test_the_proposal_fits_what_happened(farm):
    farm.run(TESTS, "--dut-report=out")
    page = (farm.path / "out/report.html").read_text()
    proposal = page.partition("- test: ")[2].partition("</pre>")[0].replace("&quot;", '"')
    proposal = proposal.replace("&#x27;", "'").replace("reference:", f"reference: {LINK}")
    (farm.path / "known.yaml").write_text(f"- test: {proposal}")

    assert farm.run(TESTS, "--dut-known=known.yaml").ret == 0
