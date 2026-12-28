# SPDX-License-Identifier: GPL-2.0-or-later
"""What the report knows about a round and about every test in it."""

import dataclasses
import re
from dataclasses import dataclass, field

from ..logs import SERIOUS, TRACEBACK
from ..outcome import Outcome, verdict

SECTION = re.compile(r"Captured (.*) (?:setup|call|teardown)", re.DOTALL)
DEVICE_LOG = "device log "
FROM_CORE = (
    *("reason", "place", "kind", "system", "model", "impact"),
    *("version", "commit", "image", "drivers", "remarks", "repeated_after"),
)

TROUBLE = re.compile(r"\b(\w*error|\w*exception|critical|fatal|failed|crash\w*)\b", re.IGNORECASE)
MOST_LINES = 40
LAST_LINES = 10
LONGEST_LINE = 400

COLOURS = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff]")


@dataclass
class Case:
    """One test at one place."""

    test: str
    outcome: str
    reason: str = ""
    seconds: float = 0
    place: str = ""
    kind: str = ""
    system: str = ""  # what it runs, such as enigma2; empty when nobody says so
    model: str = ""
    receiver: bool = False
    impact: str = ""
    version: str = ""
    commit: str = ""
    image: str = ""
    drivers: str = ""
    remarks: str = ""
    repeated_after: str = ""
    others: dict = field(default_factory=dict)  # other properties, such as openwebif.commit
    needs: list = field(default_factory=list)
    messages: list = field(default_factory=list)  # one for every phase that failed
    traceback: str = ""
    logs: list = field(default_factory=list)  # of the device: (name, text)
    output: list = field(default_factory=list)  # what the test printed: (name, text)
    evidence: list = field(default_factory=list)  # see evidence.py
    command: str = ""  # runs this test again
    expected: str = ""  # why this failure does not count
    reference: str = ""  # where a known deviation is described
    counts: str = ""  # over earlier rounds
    left_out: list = field(default_factory=list)  # from the public version

    @property
    def new(self):
        """Tell whether somebody has to look at this."""
        return self.outcome in (Outcome.FAILED, Outcome.NO_RESULT) and not self.expected

    @property
    def tested(self):
        return self.outcome in (Outcome.PASSED, Outcome.FAILED)

    def of(self, kind):
        return [one for one in self.evidence if one["is"] == kind]

    @property
    def all_logs(self):
        return self.logs + [(one["name"], one["text"]) for one in self.of("log")]


@dataclass
class Round:
    """One run of pytest."""

    started: str  # the time, in UTC
    tool: str  # the version of dvb-testfarm
    seconds: float = 0
    cases: list = field(default_factory=list)
    errors: list = field(default_factory=list)  # files that pytest could not read: (name, text)
    not_run: list = field(default_factory=list)  # tests that did not get their turn
    earlier: list = field(default_factory=list)  # evidence of earlier rounds
    notes: list = field(default_factory=list)
    log_errors: list = field(default_factory=list)  # with --dut-logcheck; see logcheck.py
    unread_logs: list = field(default_factory=list)  # (where, why)
    statement: str = ""
    public: bool = False

    def count(self, outcome):
        return sum(case.outcome == outcome for case in self.cases)

    @property
    def good(self):
        return (
            any(case.tested for case in self.cases)
            and not any(case.new for case in self.cases)
            and not self.errors
            and not self.not_run
            and not self.new_log_errors
            and not self.unread_logs
        )

    @property
    def new_log_errors(self):
        return [error for error in self.log_errors if not error.reference]

    @property
    def headline(self):
        failed = sum(case.new and case.outcome == Outcome.FAILED for case in self.cases)
        no_result = sum(case.new and case.outcome == Outcome.NO_RESULT for case in self.cases)
        parts = []
        if failed:
            parts.append(plural(failed, "new failure"))
        if self.errors:
            parts.append(plural(len(self.errors), "file") + " could not be read")
        if no_result:
            parts.append(plural(no_result, "test") + " without a result")
        if self.not_run:
            parts.append(plural(len(self.not_run), "test") + " not run")
        if self.new_log_errors:
            parts.append(plural(len(self.new_log_errors), "new error") + " in the logs")
        if self.unread_logs:
            parts.append(plural(len(self.unread_logs), "log") + " could not be read")
        if parts:
            return ", ".join(parts)
        return "No new failures" if self.good else "Nothing was tested"


def plural(count, noun):
    return f"{count} {noun}{'' if count == 1 else 's'}"


def make_case(test, reports, evidence=(), needs=(), receiver=False):
    """Return the case for one test, from the reports of pytest."""
    outcome, reason = verdict(reports)
    properties = {}
    for report in reports:
        properties.update(report.user_properties)
    core = {
        name: str(properties[f"dut.{name}"]) for name in FROM_CORE if f"dut.{name}" in properties
    }
    others = {
        name.removeprefix("dut."): str(value)
        for name, value in properties.items()
        if name.startswith("dut.") and name.removeprefix("dut.") not in (*FROM_CORE, "outcome")
    }
    expected = ""
    if outcome is Outcome.FAILED and reason.startswith("expected: "):
        expected = "the test itself says that it fails"
    case = Case(
        **{
            "test": test,
            "outcome": str(outcome),
            "reason": reason,
            "seconds": sum(report.duration for report in reports),
            "receiver": receiver,
            "needs": list(needs),
            "evidence": list(evidence),
            "expected": expected,
            "others": others,
            **core,
        }
    )
    wrong = [
        report
        for report in reports
        if report.failed or (report.skipped and hasattr(report, "wasxfail"))
    ]
    case.messages = [message(report) for report in wrong]
    case.traceback = "\n\n".join(report.longreprtext for report in wrong)
    for title, text in reports[-1].sections:  # the last one has the sections of all phases
        found = SECTION.fullmatch(title)
        if found and found[1].startswith(DEVICE_LOG):
            case.logs.append((found[1].removeprefix(DEVICE_LOG), text))
        elif found:
            case.output.append((title.removeprefix("Captured "), text))
    return case


def message(report):
    crash = getattr(report.longrepr, "reprcrash", None)
    return crash.message if crash else str(report.longrepr or "")


def relevant(text):
    """Return the lines of a log that matter: exceptions and errors, or else its end."""
    lines = text.splitlines()
    chosen, inside = [], False
    for number, line in enumerate(lines):
        if TRACEBACK in line:
            inside = True
            chosen.append(number)
        elif inside:
            chosen.append(number)
            # An exception ends at the first line that is not indented.
            inside = line.startswith((" ", "\t")) or not line.strip()
        elif SERIOUS.search(line) or TROUBLE.search(line):
            chosen.append(number)
    chosen = chosen or list(range(max(0, len(lines) - LAST_LINES), len(lines)))
    cut = len(chosen) - MOST_LINES
    chosen = chosen[-MOST_LINES:]
    shown = [f"({plural(cut, 'earlier line')} like these left out)"] if cut > 0 else []
    previous = None
    for number in chosen:
        if previous is not None and number != previous + 1:
            shown.append("[...]")
        line = lines[number]
        shown.append(line[:LONGEST_LINE] + " [...]" * (len(line) > LONGEST_LINE))
        previous = number
    return "\n".join(shown)


def printable(text):
    """Return the text without colours and other codes for a terminal."""
    return CONTROL.sub("", COLOURS.sub("", text).replace("\r\n", "\n").replace("\r", "\n"))


def change_texts(value, change):
    """Return a copy of a value with every text in it changed."""
    if isinstance(value, str):
        return change(value)
    if isinstance(value, dict):
        return {key: change_texts(part, change) for key, part in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(change_texts(part, change) for part in value)
    if dataclasses.is_dataclass(value):
        parts = {
            part.name: change_texts(getattr(value, part.name), change)
            for part in dataclasses.fields(value)
        }
        return type(value)(**parts)
    return value
