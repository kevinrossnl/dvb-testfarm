# SPDX-License-Identifier: GPL-2.0-or-later
"""The four outcomes of a test, and the way to say that there is none."""

from enum import StrEnum

import pytest


class Outcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    NO_RESULT = "no result"  # the test farm went wrong, not the software under test
    SKIPPED = "skipped"


class Reason(StrEnum):
    """Why a test has no result."""

    BUSY = "busy"  # somebody else kept using the device
    UNHEALTHY = "unhealthy"  # the health check failed, now or earlier in this run
    CONNECTION = "connection"  # the device stopped answering
    INTERRUPTED = "interrupted"  # Ctrl-C
    POWER = "power"  # there is a power cut, or that is not known
    NOT_RESTORED = "not restored"  # the device is not as it was before the test
    ERROR = "error"  # anything else that went wrong in the test farm


class NoResult(pytest.fail.Exception):
    """Raised by a place, or by its device, when the test farm itself goes wrong.

    Only this exception gives the outcome `no result`. Every other exception
    counts as a failure of the test. It builds on the exception of
    ``pytest.fail``, so that ``except Exception`` in a test does not swallow it.
    """

    def __init__(self, reason, detail, repeat=None):
        self.reason = Reason(reason)
        self.detail = detail
        if repeat is None:
            repeat = self.reason not in (Reason.INTERRUPTED, Reason.NOT_RESTORED)
        self.repeat = repeat
        super().__init__(f"no result: {self.reason}: {detail}", pytrace=False)


def find_no_result(error):
    """Return the NoResult in an exception; None when anything else went wrong too."""
    if isinstance(error, NoResult):
        return error
    if isinstance(error, BaseExceptionGroup):
        found = [find_no_result(part) for part in error.exceptions]
        if all(found):
            return found[0]
    return None


def verdict(reports):
    """Return the outcome of a test and the reason, from the reports of its phases.

    The first phase that went wrong decides. What goes wrong while cleaning up
    after a failed test does not hide that failure.
    """
    for report in reports:
        if report.failed:
            if no_result := getattr(report, "dut_no_result", None):
                return Outcome.NO_RESULT, ": ".join(no_result)
            return Outcome.FAILED, ""
        if hasattr(report, "wasxfail"):
            if report.skipped:
                return Outcome.FAILED, f"expected: {report.wasxfail}"
        elif report.skipped:
            longrepr = report.longrepr
            reason = longrepr[2] if isinstance(longrepr, tuple) else str(longrepr)
            return Outcome.SKIPPED, reason.removeprefix("Skipped: ")
    return Outcome.PASSED, ""
