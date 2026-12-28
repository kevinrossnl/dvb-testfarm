# SPDX-License-Identifier: GPL-2.0-or-later
"""Texts to paste: the statement about a round, and the steps for a failure."""

import statistics
from decimal import Decimal

from ..outcome import Outcome
from ..own_change import short
from .cases import plural, relevant

KINDS = {
    "pc": "enigma2 on the pc",
    "image": "a receiver image in a container",
    "receiver": "a receiver",
}
ONLY_ON_A_RECEIVER = (
    "a receiver: none was used, so nothing is known about tuners, scanning, video, CEC,"
    " standby, the front display, the kernel and drivers"
)
MOST_NAMES = 5
MOST_STEPS = 50  # random keys give thousands; the last ones matter


def what(case):
    """Say on what a test ran: model, image, version and drivers."""
    kind = KINDS.get(case.kind, case.kind) or "an unknown place"
    parts = [f"{case.model} ({kind.removeprefix('a ')})" if case.model else kind]
    if case.image:
        parts.append(f"image {case.image}")
    elif case.receiver:
        parts.append("image not known")
    if case.version:
        parts.append(f"{case.system or 'version'} {case.version}")
    if case.commit:
        parts.append(f"commit {short(case.commit)}")
    parts += [
        f"{name.replace('.commit', ' commit')} {short(value)}"
        for name, value in case.others.items()
        if name.endswith(".commit")
    ]
    if not case.version and not case.commit:
        parts.append("version not known")
    if case.drivers:
        parts.append(f"drivers {case.drivers}")
    elif case.receiver:
        parts.append("drivers not known")
    return ", ".join(parts)


def grouped(cases, key):
    groups = {}
    for case in cases:
        groups.setdefault(key(case), []).append(case)
    return groups.items()


def names(tests):
    more = f" and {len(tests) - MOST_NAMES} more" if len(tests) > MOST_NAMES else ""
    return ", ".join(tests[:MOST_NAMES]) + more


def statement(round):
    """Return the statement: tested on, not tested on, and why."""
    lines = ["Tested on:"]
    tested = [case for case in round.cases if case.tested]
    for place, cases in grouped([case for case in tested if case.kind], what):
        passed = sum(case.outcome == Outcome.PASSED for case in cases)
        counts = [f"{passed} passed"] if passed else []
        if len(cases) > passed:
            counts.append(f"{len(cases) - passed} failed")
        lines.append(f"- {place}: {', '.join(counts)}")
        for case in cases:
            if case.outcome == Outcome.FAILED:
                why = f" ({case.expected})" if case.expected else ""
                lines.append(f"  - failed: {case.test}{why}")
    plain = [case for case in tested if not case.kind]
    if plain:
        failed = [case for case in plain if case.outcome == Outcome.FAILED]
        text = f"- no device needed: {len(plain) - len(failed)} passed"
        lines.append(text + (f", {len(failed)} failed" if failed else ""))
        lines += [f"  - failed: {case.test}" for case in failed]
    if len(lines) == 1:
        lines.append("- nothing")

    if round.new_log_errors:
        lines += ["", "New in the logs, not always because of a test:"]
        lines += [f"- new error in the logs of {error}" for error in round.new_log_errors]

    lines += ["", "Not tested on:"]
    if not any(case.receiver for case in tested):
        lines.append(f"- {ONLY_ON_A_RECEIVER}")
    untested = [case for case in round.cases if not case.tested]
    for (outcome, reason), cases in grouped(untested, lambda case: (case.outcome, case.reason)):
        why = f"{outcome}: {reason}" if reason else outcome
        lines.append(f"- {names([case.test for case in cases])} ({why})")
    if round.not_run:
        lines.append(f"- {names(round.not_run)} (the round was stopped)")
    if round.errors:
        lines.append(f"- {names([name for name, _ in round.errors])} (could not be read)")
    if lines[-1] == "Not tested on:":
        lines.append("- anything else than the above")
    return "\n".join(lines) + "\n"


def fenced(text):
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}\n{text.rstrip()}\n{fence}"


def last_steps(steps):
    """Return how many steps are left out, and the last ones."""
    left_out = max(0, len(steps) - MOST_STEPS)
    return left_out, steps[left_out:]


def failure(case, tool):
    """Return the steps to repeat a failure, with what went wrong, as Markdown."""
    parts = [f"## {case.outcome.capitalize()}: {case.test}"]
    ran = "Ran on" if case.outcome == Outcome.NO_RESULT else "Tested on"
    about = [f"{ran}: {what(case)}" if case.kind else "No device needed"]
    if case.reason and case.outcome == Outcome.NO_RESULT:
        about.append(f"Reason: {case.reason}")
    if case.counts:
        about.append(f"Counted: {case.counts}")
    if case.expected:
        about.append(f"Known: {case.expected}")
    parts.append("\n".join(f"- {line}" for line in about))

    left_out, steps = last_steps([one["text"] for one in case.of("step")])
    if steps:
        numbered = f"({plural(left_out, 'earlier step')} left out)\n\n" if left_out else ""
        numbered += "\n".join(
            f"{number}. {step}" for number, step in enumerate(steps, left_out + 1)
        )
        parts.append(f"### Steps\n\n{numbered}")
    if case.command:
        parts.append(f"### Run the test again (dvb-testfarm {tool})\n\n{fenced(case.command)}")
    if any(case.messages) and case.outcome == Outcome.FAILED:
        parts.append("### What happened\n\n" + fenced("\n\n".join(filter(None, case.messages))))
    logs = [(name, relevant(text)) for name, text in case.all_logs if text.strip()]
    if logs:
        parts.append(
            "### In the logs\n\n" + "\n\n".join(f"{name}:\n\n{fenced(text)}" for name, text in logs)
        )
    return "\n\n".join(parts) + "\n"


# Measurements


def number(value):
    if abs(value) >= 1000 or value == int(value):
        return f"{value:.0f}"
    return format(Decimal(f"{value:.3g}"), "f")


def measured(one):
    """Return a measurement as texts: before, after, difference, and what it is worth."""
    unit = one["unit"]
    middle = {side: statistics.median(one[side]) for side in ("before", "after")}
    found = {"name": one["name"]}
    for side in ("before", "after"):
        values = one[side]
        found[side] = f"{number(middle[side])} {unit}"
        found[f"{side} spread"] = (
            f"{number(min(values))} to {number(max(values))} in {len(values)} measurements"
            if len(values) > 1
            else "measured once"
        )
    change = middle["after"] - middle["before"]
    sign = "+" if change > 0 else "\u2212" if change < 0 else ""
    found["difference"] = f"{sign}{number(abs(change))} {unit}"
    if middle["before"]:
        share = abs(change / middle["before"]) * 100
        found["difference"] += f" ({sign}{share:.0f}%)"
    if min(len(one["before"]), len(one["after"])) < 2:
        found["note"] = "Measured once, so this can be chance."
    elif max(min(one["before"]), min(one["after"])) <= min(max(one["before"]), max(one["after"])):
        found["note"] = "The values before and after overlap, so this can be chance."
    else:
        found["note"] = "The values before and after do not overlap."
    return found
