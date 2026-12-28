# SPDX-License-Identifier: GPL-2.0-or-later
"""Run tests on every variant of enigma2, and show the outcomes next to each other.

Usage: python -m dvb_testfarm.findings.variants TEST... [options of pytest]

A test for something that one project repaired may fail in the other two, or in a
later version of the same one. Every device runs the first commit in its `builds`;
a commit that a test itself asks for is ignored here. docs/findings.md explains it.

Exit status: 0 every test passed or was skipped; 1 something else; otherwise the
exit status of pytest.
"""

import re
import sys

import pytest

from ..outcome import Outcome

VARIANTS = ("openatv", "openpli", "openvix")
NOTHING = "not run"
PINNED = "enigma2.commit="


class Variants:
    """The plugin for pytest that runs every test once for each variant."""

    def __init__(self, variants=VARIANTS):
        self.variants = variants
        self.rows = {}  # name of a test -> variant -> outcome
        self.tests = {}  # name of a test in pytest -> (name, variant)
        self.commits = {}
        self.messages = {}

    @pytest.hookimpl(tryfirst=True)
    def pytest_generate_tests(self, metafunc):
        if "dut" not in metafunc.fixturenames:
            return
        metafunc.fixturenames.append("dut_variant")
        metafunc.parametrize(
            "dut_variant",
            [
                pytest.param(name, id=name, marks=pytest.mark.dut(f"enigma2.variant={name}"))
                for name in self.variants
            ],
        )

    @pytest.hookimpl(tryfirst=True)
    def pytest_collection_modifyitems(self, items):
        for item in items:
            variant = getattr(item, "callspec", None) and item.callspec.params.get("dut_variant")
            if variant is None:
                continue
            for node in item.listchain():
                node.own_markers[:] = [without_commit(mark) for mark in node.own_markers]
            name = re.sub(rf"\[{variant}(-|\])", lambda m: "[" if m[1] == "-" else "", item.nodeid)
            self.rows.setdefault(name, dict.fromkeys(self.variants, NOTHING))
            self.tests[item.nodeid] = name, variant

    def pytest_runtest_logreport(self, report):
        if report.nodeid not in self.tests:
            return
        name, variant = self.tests[report.nodeid]
        properties = dict(report.user_properties)
        self.rows[name][variant] = properties.get("dut.outcome", NOTHING)
        if commit := properties.get("dut.commit"):
            self.commits[variant] = commit
        if not report.passed and (name, variant) not in self.messages:
            crash = getattr(report.longrepr, "reprcrash", None)
            text = crash.message if crash else str(report.longrepr)
            if isinstance(report.longrepr, tuple):  # skipped: file, line, reason
                text = report.longrepr[2]
            self.messages[name, variant] = text.strip().splitlines()[0]

    def fine(self):
        outcomes = [outcome for row in self.rows.values() for outcome in row.values()]
        return bool(outcomes) and set(outcomes) <= {Outcome.PASSED, Outcome.SKIPPED}

    def table(self):
        heads = [f"{name} {self.commits.get(name, 'unknown')[:12]}" for name in self.variants]
        rows = [["", *heads], *([name, *row.values()] for name, row in self.rows.items())]
        widths = [max(len(str(row[n])) for row in rows) for n in range(len(rows[0]))]
        lines = [
            "  ".join(str(cell).ljust(width) for cell, width in zip(row, widths, strict=True))
            for row in rows
        ]
        for (name, variant), message in self.messages.items():
            lines.append(f"\n{name}, {self.rows[name][variant]} on {variant}:\n  {message}")
        return "\n".join(line.rstrip() for line in lines)


def without_commit(mark):
    """Return the mark without the commit of enigma2 that it asks for."""
    pinned = [text for text in mark.args if str(text).startswith(PINNED)]
    if mark.name != "dut" or not pinned:
        return mark
    left = [text for text in mark.args if text not in pinned]
    return pytest.mark.dut(*left, **mark.kwargs).mark


def main(arguments):
    if not arguments or arguments[0] in ("-h", "--help"):
        print(__doc__.strip())
        return pytest.ExitCode.OK if arguments else pytest.ExitCode.USAGE_ERROR
    variants = Variants()
    status = pytest.main(
        ["-W", "ignore::pytest.PytestAssertRewriteWarning", *arguments], plugins=[variants]
    )
    if status not in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED):
        return status
    print(f"\n{variants.table()}")
    return int(not variants.fine())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
