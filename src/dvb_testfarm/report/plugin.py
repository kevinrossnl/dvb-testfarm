# SPDX-License-Identifier: GPL-2.0-or-later
"""The part of the plugin for pytest that makes the report."""

import shlex
import time
import uuid
from datetime import UTC, datetime
from importlib.metadata import version

import pytest

from ..needs import Impact
from ..outcome import Outcome
from ..plugin import FARM, needs_of, uses_dut
from ..secrets import HIDDEN
from . import history, known
from .cases import Round, change_texts, make_case, plural, printable
from .evidence import RECORDER
from .logcheck import LogCheck
from .page import page
from .public import make_public, private_words
from .texts import statement

FILES = ("report.html", "public.html", "statement.md")
WITHOUT_COMMIT = "without the commit it has to fail"


def pytest_addoption(parser):
    group = parser.getgroup("dvb-testfarm-report", "dvb-testfarm: the report")
    group.addoption(
        "--dut-report",
        metavar="FOLDER",
        help=f"write {', '.join(FILES)} in this folder",
    )
    group.addoption(
        "--dut-history",
        metavar="FILE",
        help="add the outcomes to this file, and count over all rounds in it",
    )
    group.addoption(
        "--dut-known",
        metavar="FILE",
        help="a list of known deviations; those do not make the round fail",
    )
    group.addoption(
        "--dut-logcheck",
        action="append",
        default=[],
        metavar="WHAT",
        help="a new error in these logs makes the round fail: `devices`, or `docker:NAME` for"
        " a container that runs already; may be given more than once",
    )


@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    option = config.option
    if hasattr(config, "workerinput"):  # a worker of pytest-xdist
        return
    if option.dut_report or option.dut_history or option.dut_known or option.dut_logcheck:
        config.pluginmanager.register(Reporter(config), "dvb-testfarm-report")


def find_replay(config):
    """Return the plugin of dvb_testfarm.replay, if that is what runs."""
    # Not by its class: `python -m` makes that a class of __main__.
    for plugin in config.pluginmanager.get_plugins():
        if type(plugin).__name__ == "Replay" and hasattr(plugin, "pairs"):
            return plugin
    return None


class Reporter:
    def __init__(self, config):
        self.config = config
        folder = config.invocation_params.dir
        option = config.option
        self.folder = folder / option.dut_report if option.dut_report else None
        self.history = folder / option.dut_history if option.dut_history else None
        self.known = known.read_known(folder / option.dut_known) if option.dut_known else []
        self.logcheck = LogCheck(option.dut_logcheck, self.known)
        if self.folder:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                for name in FILES:  # an old report must not pass for this one
                    (self.folder / name).unlink(missing_ok=True)
            except OSError as error:
                raise pytest.UsageError(f"--dut-report: {error.strerror}") from None
        self.round_id = uuid.uuid4().hex
        self.started = datetime.now(UTC)
        self.clock = time.monotonic()
        self.reports = {}  # of the tests that are not done yet
        self.items = {}
        self.cases = []
        self.errors = []
        self.failures = {}  # how many reports of a test failed
        self.lines = []  # for the terminal

    def pytest_sessionstart(self, session):
        if not session.config.option.collectonly:
            self.logcheck.start()

    # During the round

    def pytest_collectreport(self, report):
        if report.failed:
            self.errors.append((report.nodeid or "pytest", report.longreprtext))

    @pytest.hookimpl(tryfirst=True)  # before the fixtures
    def pytest_runtest_setup(self, item):
        self.items[item.nodeid] = item
        if self.folder:
            RECORDER.begin()

    def pytest_runtest_logreport(self, report):
        self.reports.setdefault(report.nodeid, []).append(report)

    def pytest_runtest_logfinish(self, nodeid):
        self._finish(nodeid)

    def _finish(self, nodeid):
        evidence = RECORDER.end()
        reports, item = self.reports.pop(nodeid, None), self.items.pop(nodeid, None)
        if not reports:
            return
        needs = needs_of(item) if item and uses_dut(item) else None
        case = make_case(
            nodeid,
            reports,
            evidence,
            needs=[need.text for need in needs.must] if needs else [],
        )
        case.receiver = any(
            place.receiver for place in self.places if place.device.name == case.place
        )
        case.command = self._command(nodeid, case)
        found = known.find(case, self.known) if case.outcome == Outcome.FAILED else []
        if found:
            case.reference = ", ".join(entry["reference"] for entry in found)
            case.expected = f"a known deviation: {case.reference}"
        self.failures[nodeid] = sum(
            report.failed and not hasattr(report, "wasxfail") for report in reports
        )
        self.cases.append(case)

    @property
    def places(self):
        farm = self.config.stash.get(FARM, None)
        return farm.places if farm else []

    def _command(self, nodeid, case):
        replay = find_replay(self.config)
        option = self.config.option
        if replay and nodeid in replay.tests:
            pair, _ = replay.tests[nodeid]
            name = next(name for name, one in replay.pairs.items() if one is pair)
            words = ["python", "-m", "dvb_testfarm.replay", replay.asked, name]
        else:
            words = ["pytest", nodeid]
        if case.place:
            words.append(f"--dut={case.place}")
        if option.dut_impact != Impact.SAFE.text:
            words.append(f"--dut-impact={option.dut_impact}")
        if option.dut_config:
            words.append(f"--dut-config={option.dut_config}")
        # Not --dut-allow-in-use: whoever repeats this has to agree again.
        return shlex.join(words)

    # After the round

    # The plugin itself closes the places after this, and then may still fail.
    @pytest.hookimpl(tryfirst=True)
    def pytest_sessionfinish(self, session):
        for nodeid in list(self.reports):  # after Ctrl-C
            self._finish(nodeid)
        self._expect_replay()
        self._forgive(session)
        done = {case.test for case in self.cases}
        self.round = Round(
            started=f"{self.started:%Y-%m-%d %H:%M} UTC",
            seconds=time.monotonic() - self.clock,
            tool=version("dvb-testfarm"),
            cases=self.cases,
            errors=self.errors,
            not_run=[
                item.nodeid
                for item in getattr(session, "items", [])
                if item.nodeid not in done and not session.config.option.collectonly
            ],
        )
        if session.config.option.collectonly:
            return
        self._check_logs(session)
        try:
            self._write()
        except OSError as error:
            self.lines.append(f"error: the report could not be written: {error.strerror}")
            if session.exitstatus == pytest.ExitCode.OK:
                session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def _expect_replay(self):
        replay = find_replay(self.config)
        for case in self.cases if replay else ():
            pair, moment = replay.tests.get(case.test, (None, None))
            if (
                moment == "before"
                and case.outcome == Outcome.FAILED
                and not pair.problem(replay.commit)
            ):
                case.expected = WITHOUT_COMMIT

    def _forgive(self, session):
        """Let the round succeed when all that failed is a known deviation."""
        for entry in [entry for entry in self.known if "test" in entry]:
            tests = [case for case in self.cases if known.fits(case.test, entry["test"])]
            if tests and all(case.outcome == Outcome.PASSED for case in tests):
                self.lines.append(
                    f"passes now, so it can leave the list: {entry['test']}: {entry['reference']}"
                )
        forgiven = [case for case in self.cases if case.reference]
        self.lines += [f"known: {case.test}: {case.reference}" for case in forgiven]
        if (
            forgiven
            and session.exitstatus == pytest.ExitCode.TESTS_FAILED
            and not session.shouldfail  # stopped by -x, so not everything ran
            and session.testsfailed == sum(self.failures[case.test] for case in forgiven)
        ):
            session.exitstatus = pytest.ExitCode.OK
            self.lines.append(f"{plural(len(forgiven), 'known deviation')}, no new failures")

    def _check_logs(self, session):
        """Let the round fail when there is something new in the logs, or no way to know."""
        found = self.logcheck.finish(
            [case for case in self.cases if case.expected != WITHOUT_COMMIT],
            {place.device.name: place.device for place in self.places},
        )
        self.round.log_errors, self.round.unread_logs = found.errors, found.unread
        self.round.notes += [f"The {note}." for note in found.notes]
        self.lines += found.notes
        for error in found.errors:
            known = f": {error.reference}" if error.reference else ""
            self.lines.append(f"{'known' if known else 'new'} in the logs: {error}{known}")
        for where, reason in found.unread:
            self.lines.append(f"error: the log of {where} could not be read: {reason}")
        if (found.new or found.unread) and session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def _write(self):
        # A secret can be registered after its text was handed over, so clean everything again.
        round = change_texts(self.round, lambda text: printable(HIDDEN.clean(text)))
        if self.history:
            history.add(self.history, self.round_id, round.started, round.cases)
            entries, bad = history.read(self.history)
            history.add_counts(round.cases, entries, self.round_id)
            round.earlier = history.earlier(entries, self.round_id)
            if bad:
                round.notes.append(f"{plural(bad, 'line')} of the history could not be read.")
        if not self.folder:
            return
        words = private_words([place.device for place in self.places], self.config.rootpath)
        public = make_public(round, words + self.logcheck.names)
        # The statement is there to share, so the private report shows the public one too.
        round.statement = public.statement = statement(public)
        for name, text in zip(FILES, (page(round), page(public), public.statement), strict=True):
            (self.folder / name).write_text(text, encoding="utf-8")
        self.lines.append(f"written: {self.folder / 'report.html'}")

    def pytest_terminal_summary(self, terminalreporter):
        if self.lines:
            terminalreporter.section("report")
            for line in self.lines:
                terminalreporter.write_line(HIDDEN.clean(line))
