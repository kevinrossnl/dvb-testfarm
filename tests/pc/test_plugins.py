# SPDX-License-Identifier: GPL-2.0-or-later
"""A plugin with a recipe is put on the build, at the commit that a test asks for."""

import xml.etree.ElementTree as ElementTree

import pytest

from dvb_testfarm.places.pc import plugins

from .conftest import AFTER, BEFORE, BUILD

LATEST = "9" * 40


@pytest.fixture
def owif(pc):
    pc.plugin_commits({"": LATEST, "2222222^": BEFORE, "2222222": AFTER})
    return pc


def properties(owif):
    cases = ElementTree.parse(owif.path / "junit.xml").iter("testcase")
    return {
        case.get("name"): {each.get("name"): each.get("value") for each in case.iter("property")}
        for case in cases
    }


def test_only_for_a_test_that_asks(owif):
    result = owif.run(
        f"""
def test_without(dut):
    assert dut.python("result = openwebif") is None

@pytest.mark.dut("openwebif")
def test_default(dut):
    assert dut.python("result = openwebif") == "{LATEST}"

@pytest.mark.dut("openwebif.commit=2222222^")
def test_commit(dut):
    assert dut.python("result = openwebif") == "{BEFORE}"
""",
        "--junit-xml=junit.xml",
    )

    result.assert_outcomes(passed=3)
    found = properties(owif)
    assert "dut.openwebif.commit" not in found["test_without"]
    assert found["test_default"]["dut.openwebif.commit"] == LATEST
    assert found["test_commit"]["dut.openwebif.commit"] == BEFORE
    assert {each["dut.commit"] for each in found.values()} == {BUILD}


def test_made_once_for_every_commit(owif):
    owif.run(
        """
@pytest.mark.parametrize("number", range(3))
@pytest.mark.dut("openwebif.commit=2222222")
def test_it(dut, number): pass
"""
    ).assert_outcomes(passed=3)

    assert len([line for line in owif.calls("build") if "--output=-" in line]) == 1


def test_enigma2_and_the_plugin_each_at_a_commit(owif):
    owif.run(
        f"""
@pytest.mark.dut("enigma2.commit=2222222", "openwebif.commit=2222222^")
def test_it(dut):
    assert dut.python("result = [commit, openwebif]") == ["{AFTER}", "{BEFORE}"]
"""
    ).assert_outcomes(passed=1)


def test_commit_in_the_log(owif):
    result = owif.run("@pytest.mark.dut('openwebif')\ndef test_it(dut): assert 0\n")

    result.stdout.fnmatch_lines([f"commit: {BUILD}", f"openwebif: {LATEST}"])


def test_two_commits(owif):
    result = owif.run(
        "@pytest.mark.dut('openwebif.commit=2222222', 'openwebif.commit=2222222^')\n"
        "def test_it(dut): pass\n"
    )

    result.stdout.fnmatch_lines(["*asks for more than one commit: 2222222, 2222222^*"])


@pytest.mark.parametrize("need", ["openwebif.commit=main", "other.commit=2222222", "other"])
def test_what_is_not_offered(owif, need):
    result = owif.run(f"@pytest.mark.dut('{need}')\ndef test_it(dut): pass\n", "-rs")

    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines([f"*does not offer {need}"])
    assert owif.journal == []


def test_a_plugin_that_cannot_be_made_is_no_result(owif):
    owif.fail(build="no such commit")

    result = owif.run("@pytest.mark.dut('openwebif')\ndef test_it(dut): pass\n")

    result.stdout.fnmatch_lines(["*test_it: error: docker build failed: no such commit*"])
    assert owif.containers == []


def test_a_plugin_of_a_test_without_a_result_is_not_in_the_next_one(owif):
    """The first plugin was made, the second one not. The next test has none of them."""
    first, *_, last = plugins()
    result = owif.run(
        f"""
@pytest.mark.dut("{first}", "{last}.commit=3333333")
def test_no_result(dut): pass

def test_next(dut): pass
""",
        "--junit-xml=junit.xml",
    )

    result.stdout.fnmatch_lines(["*1 passed, 1 no result*"])
    assert f"dut.{first}.commit" not in properties(owif)["test_next"]
