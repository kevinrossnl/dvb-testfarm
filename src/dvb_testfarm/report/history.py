# SPDX-License-Identifier: GPL-2.0-or-later
"""Count over rounds, and remember what was tested before.

One line of JSON for every test in every round. Adding a line never changes the
earlier ones, and a line that was cut off costs only itself.
"""

import json
import os

from ..outcome import Outcome

FIELDS = ("test", "outcome", "kind", "model", "image", "version", "commit")


def add(path, round_id, started, cases):
    lines = "".join(
        json.dumps(
            {"round": round_id, "at": started}
            | {name: getattr(case, name) for name in FIELDS if getattr(case, name)}
        )
        + "\n"
        for case in cases
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as file:
        if file.seek(0, os.SEEK_END):
            file.seek(-1, os.SEEK_END)
            if file.read(1) != b"\n":  # the computer stopped halfway a line
                lines = "\n" + lines
        file.write(lines.encode())


def read(path):
    """Return the lines, and how many could not be read."""
    found, bad = [], 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
            fine = all(isinstance(entry[name], str) for name in ("round", "at", "test", "outcome"))
        except (ValueError, KeyError, TypeError):
            fine = False
        if fine:
            found.append(entry)
        else:
            bad += 1
    return found, bad


def tested_version(entry):
    return entry.get("commit") or entry.get("version") or entry.get("image") or ""


def where(entry):
    return tuple(entry.get(name, "") for name in ("test", "kind", "model", "image"))


def count(entries):
    """Return in how many rounds a test failed, as text."""
    with_result = [
        entry for entry in entries if entry["outcome"] in (Outcome.PASSED, Outcome.FAILED)
    ]
    rounds = {entry["round"] for entry in with_result}
    failed = {entry["round"] for entry in with_result if entry["outcome"] == Outcome.FAILED}
    return f"failed in {len(failed)} of {len(rounds)} rounds" if rounds else ""


def by_test(entries):
    found = {}
    for entry in entries:
        found.setdefault(entry["test"], []).append(entry)
    return found


def add_counts(cases, entries, round_id):
    """Fill in `counts`. The entries hold this round too."""
    tests = by_test(entries)
    for case in cases:
        mine = tests.get(case.test, [])
        now = [entry for entry in mine if entry["round"] == round_id]
        if len({entry["round"] for entry in mine}) < 2 or not now:
            continue
        parts = [count(mine)] if count(mine) else []
        same = [entry for entry in mine if tested_version(entry) == tested_version(now[-1])]
        if tested_version(now[-1]) and len(same) != len(mine) and count(same):
            parts.append(f"with this version: {count(same)}")
        without = {entry["round"] for entry in mine if entry["outcome"] == Outcome.NO_RESULT}
        if without:
            parts.append(
                f"no result in {len(without)} of {len({entry['round'] for entry in mine})}"
            )
        before = [e for e in mine if where(e) == where(now[-1]) and e["round"] != round_id]
        if before and before[-1]["outcome"] != case.outcome:
            parts.append(f"the time before: {before[-1]['outcome']}")
        case.counts = "; ".join(parts)


def earlier(entries, round_id):
    """Return the last result at every place that this round did not test.

    `old` tells that the same test has run on another version since.
    """
    last = {}
    for entry in entries:
        if entry["outcome"] in (Outcome.PASSED, Outcome.FAILED):
            last[where(entry)] = entry
    newest = {entry["test"]: tested_version(entry) for entry in last.values()}
    for test, mine in by_test(entries).items():
        tested = [entry for entry in mine if entry["outcome"] in (Outcome.PASSED, Outcome.FAILED)]
        if tested:
            newest[test] = tested_version(tested[-1])
    return [
        {**entry, "old": tested_version(entry) != newest[entry["test"]]}
        for entry in sorted(last.values(), key=lambda entry: entry["at"], reverse=True)
        if entry["round"] != round_id
    ]
