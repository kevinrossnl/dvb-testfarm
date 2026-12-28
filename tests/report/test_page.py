# SPDX-License-Identifier: GPL-2.0-or-later
"""The report of a whole round, as pytest makes it."""

import re
from html.parser import HTMLParser

import pytest

from dvb_testfarm.report.cases import Case, Round
from dvb_testfarm.report.page import page
from dvb_testfarm.report.texts import MOST_STEPS

from .test_evidence import png

ROUND = f"""
from dvb_testfarm.report import evidence

@pytest.mark.dut("skins", impact="safe")
def test_menu(dut):
    evidence.step("press MENU")
    evidence.pictures("the menu", {{"before": bytes.fromhex("{png().hex()}"),
                                   "after": bytes.fromhex("{png().hex()}")}})
    evidence.compare("settings", "same\\na=1\\n", "same\\na=2\\n")
    evidence.measure("open", before=[0.5, 0.6], after=[0.1, 0.2], unit="s")
    raise KeyError("<script>alert(1)</script>")

@pytest.mark.dut("skins", impact="safe")
def test_fine(dut):
    evidence.picture("a screen", bytes.fromhex("{png().hex()}"))

@pytest.mark.dut("tuners>=2")
def test_tuners(dut): pass

@pytest.mark.dut("skins")
def test_lost(dut): dut.lose_connection()

@pytest.mark.xfail(reason="not made yet")
def test_later(): assert 0
"""


class Page(HTMLParser):
    """Collects what the page would fetch, and checks that every tag is closed."""

    def __init__(self, text):
        super().__init__()
        self.open, self.fetched, self.scripts = [], [], 0
        self.feed(text)

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        for name in ("src", "srcset", "data", "poster", "action"):
            if name in attributes:
                self.fetched.append(attributes[name])
        if tag == "link":
            self.fetched.append("link")
        self.scripts += tag == "script"
        if tag not in ("meta", "img", "br"):
            self.open.append(tag)

    def handle_endtag(self, tag):
        assert self.open.pop() == tag


@pytest.fixture
def report(farm):
    farm.device(
        "desk",
        model="Example 4K",
        properties={"skins": True},
        script={"logs": {"enigma2": "start\n" * 200 + "KeyError: 'x'\nan error\n"}},
    )
    result = farm.run(ROUND, "--dut-report=out", "--dut-repeat=0")
    assert result.ret == 1
    return (farm.path / "out/report.html").read_text()


def test_one_file_that_needs_nothing_else(farm, report):
    page = Page(report)

    assert page.open == []
    assert len(page.fetched) == 3
    assert all(address.startswith("data:image/png;base64,") for address in page.fetched)
    assert not re.search(r"@import|url\(", report)
    assert "default-src 'none'" in report


def test_what_a_test_says_is_never_code(report):
    assert Page(report).scripts == 1
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in report


def test_every_test_has_its_outcome_version_place_and_evidence(report):
    assert "<h1>1 new failure, 1 test without a result</h1>" in report
    assert "2 failed, 1 no result, 1 passed, 1 skipped, 1 of the failures expected" in report
    tests = dict(
        re.findall(
            r'<span class="name">(\w+)</span>(.*?)(?=<details class="test|</main>)', report, re.S
        )
    )
    assert list(tests) == ["test_menu", "test_lost", "test_later", "test_fine", "test_tuners"]
    for name in ("test_menu", "test_fine", "test_lost"):
        assert "<dt>Place</dt><dd>desk</dd>" in tests[name]
        assert "<dt>Commit</dt><dd>0123abc</dd>" in tests[name]
        assert "Example 4K (fake), image example 1.0, commit 0123abc" in tests[name]
    assert "1 picture, 1 log" in tests["test_fine"]
    assert "2 pictures, 1 log, 1 comparison, 1 measurement" in tests["test_menu"]
    assert "<del>-a=1</del><ins>+a=2</ins>" in tests["test_menu"]
    assert "What happened</dt><dd>KeyError: " in tests["test_menu"]
    assert "does not offer tuners&gt;=2" in tests["test_tuners"]
    assert "connection: the device stopped answering" in tests["test_lost"]


@pytest.mark.parametrize(("system", "label"), [("lantern", "lantern"), ("", "Version")])
def test_the_version_has_the_name_of_the_system(system, label):
    case = Case("test_a", "passed", kind="receiver", system=system, version="3.1")

    text = page(Round("2026-01-01", "1.0", cases=[case]))

    assert f"<dt>{label}</dt><dd>3.1</dd>" in text
    assert "<dt>enigma2</dt>" not in text


def test_of_many_steps_only_the_last_are_on_the_page():
    evidence = [{"is": "step", "text": f"key {number}"} for number in range(1, 4001)]
    round = Round("2026-01-01", "1.0", cases=[Case("test_a", "passed", evidence=evidence)])

    text = page(round)

    first = 4000 - MOST_STEPS + 1
    assert f"<p>{first - 1} earlier steps left out.</p>" in text
    assert f'<ol start="{first}"><li>key {first}</li>' in text
    assert text.count("<li>key ") == MOST_STEPS


def test_a_failure_comes_with_steps_and_logs(report):
    steps = report.partition("<h3>To repeat it</h3>")[2].partition("</pre>")[0]

    assert "1. press MENU" in steps
    assert "pytest test_a_failure_comes_with_steps_and_logs.py::test_menu --dut=desk" in steps
    assert "KeyError: &#x27;x&#x27;\nan error" in steps
    assert "start\nstart" not in steps
    assert "The whole log" in report and "202 lines" in report


def test_only_the_last_attempt_is_shown(farm):
    farm.device("desk", script={"flaky": ["lost", "fine"]})
    farm.run(
        """
from dvb_testfarm.report import evidence
def test_it(dut):
    evidence.step("one step")
    dut.flaky()
""",
        "--dut-report=out",
    )

    report = (farm.path / "out/report.html").read_text()
    assert report.count("<li>one step</li>") == 1
    assert "<dt>Repeated after</dt><dd>connection" in report


def test_what_a_place_tells_more_is_shown(farm):
    farm.device("desk")
    farm.run(
        "def test_it(dut, record_property): record_property('dut.shell', 'busybox')\n",
        "--dut-report=out",
    )

    for name in ("report.html", "public.html"):
        assert "<dt>shell</dt><dd>busybox</dd>" in (farm.path / "out" / name).read_text()


def test_a_place_can_hand_over_evidence(farm):
    farm.device("desk")
    farm.pytester.makeconftest(
        """
import fake_place
from dvb_testfarm.report import evidence
logs = fake_place.FakePlace.logs
def with_evidence(self):
    evidence.log("from the place", "a line")
    return logs(self)
fake_place.FakePlace.logs = with_evidence
"""
    )
    farm.run("def test_it(dut): pass\n", "--dut-report=out")

    assert "from the place" in (farm.path / "out/report.html").read_text()


def test_a_round_that_is_stopped_has_a_report(farm):
    farm.device("desk")
    result = farm.run(
        "def test_a(dut): raise KeyboardInterrupt\ndef test_b(): pass\n", "--dut-report=out"
    )

    assert result.ret == 2
    report = (farm.path / "out/report.html").read_text()
    assert "<h1>1 test without a result, 1 test not run</h1>" in report
    assert "::test_b (the round was stopped)" in report


def test_a_file_that_cannot_be_read(farm):
    farm.run("import no_such_module\n", "--dut-report=out")

    report = (farm.path / "out/report.html").read_text()
    assert "<h1>1 file could not be read</h1>" in report
    assert "no_such_module" in report


def test_an_old_report_does_not_pass_for_a_new_one(farm):
    farm.run("def test_it(): pass\n", "--dut-report=out")
    farm.device("desk")
    (farm.path / "devices.yaml").write_text("wrong")
    farm.run("def test_it(dut): pass\n", "--dut-report=out")

    assert "<h1>No new failures</h1>" not in "".join(
        path.read_text() for path in (farm.path / "out").iterdir()
    )


def test_with_xdist(farm):
    pytest.importorskip("xdist")
    farm.run("def test_a(): pass\ndef test_b(): assert 0\n", "--dut-report=out", "-n1")

    report = (farm.path / "out/report.html").read_text()
    assert "<h1>1 new failure</h1>" in report
    assert "1 failed, 1 passed" in report


REPLAY = """
from dvb_testfarm.replay import control
def test_it(dut, dut_version): assert dut_version == "after"
@control
def test_control(dut): pass
"""


def test_replay_that_proves_something_is_good(farm):
    farm.device("desk")
    farm.pytester.makeconftest(
        """
import fake_place
prepare = fake_place.FakePlace.prepare
def with_real_hashes(self, needs, test):
    prepare(self, needs, test)
    commit = self.script["versions"]["commit"]
    self.script["versions"] = {"commit": "b" * 40 if "^" in commit else "a" * 40}
fake_place.FakePlace.prepare = with_real_hashes
"""
    )
    path = farm.pytester.makepyfile(REPLAY)
    done = farm.pytester.runpython_c(
        "import sys; from dvb_testfarm.replay import main;"
        f"sys.exit(main(['aaaaaaa', {path.name!r}, '--dut-report=out']))"
    )

    assert done.ret == 0
    report = (farm.path / "out/report.html").read_text()
    assert "<h1>No new failures</h1>" in report
    assert "without the commit it has to fail" in report
    assert f"python -m dvb_testfarm.replay aaaaaaa {path.name}::test_it --dut=desk" in report
