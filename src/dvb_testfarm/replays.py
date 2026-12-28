# SPDX-License-Identifier: GPL-2.0-or-later
"""Run many replays one after the other, with a table at the end.

Usage: python -m dvb_testfarm.replays FILE [options of pytest]

Every line of FILE is what you would type after `python -m dvb_testfarm.replay`: a commit,
the tests, and options for this replay only. A line that starts with # is a remark. The
options after FILE are for all of them.

    # settings
    102bb5737b replays/t01_saved_empty_setting.py
    openwebif.commit=14d72bec replays/t05_empty_value_openwebif.py --dut-impact=reversible

Exit status: 0 every replay is proven; 1 some are not; 4 the file is not right.
"""

import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

STOPPED = 2  # what pytest answers after Ctrl-C
WORDS = {0: "PROVEN", 1: "NOT PROVEN", STOPPED: "STOPPED"}
WRONG_USE = 4


def read(text):
    """Return the arguments of every replay."""
    replays = []
    for number, line in enumerate(text.splitlines(), 1):
        try:
            words = shlex.split(line, comments=True)
        except ValueError as error:
            raise ValueError(f"line {number}: {error}") from None
        if len(words) == 1:
            raise ValueError(f"line {number}: name a test after the commit")
        if words:
            replays.append(words)
    if not replays:
        raise ValueError("there is no replay in it")
    return replays


def table(replays, outcomes):
    """Return one line for every replay. Those that did not run are in it too."""
    rows = []
    for index, words in enumerate(replays):
        if index < len(outcomes):
            status, seconds = outcomes[index]
            word = WORDS.get(status, f"NO ANSWER ({status})")
            rows.append((word, f"{seconds:.0f} s", shlex.join(words)))
        else:
            rows.append(("NOT RUN", "", shlex.join(words)))
    widths = [max(len(row[column]) for row in rows) for column in (0, 1)]
    lines = [f"{word:<{widths[0]}}  {spent:>{widths[1]}}  {what}" for word, spent, what in rows]
    proven = sum(status == 0 for status, _ in outcomes)
    return "\n".join([*lines, "", f"{proven} of {len(replays)} proven"])


def main(arguments):
    if not arguments or arguments[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if arguments else WRONG_USE
    file, *options = arguments
    try:
        replays = read(Path(file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"{file}: {getattr(error, 'strerror', None) or error}", file=sys.stderr)
        return WRONG_USE
    outcomes = []
    # Ctrl-C is for pytest, which cleans up first; then we stop as well. Not SIG_IGN: pytest
    # would get that too.
    old = signal.signal(signal.SIGINT, lambda *_: None)
    try:
        for number, words in enumerate(replays, 1):
            print(f"\n=== {number} of {len(replays)}: {shlex.join(words)}", flush=True)
            began = time.monotonic()
            command = [sys.executable, "-m", "dvb_testfarm.replay", *words, *options]
            status = subprocess.run(command).returncode
            outcomes.append((status, time.monotonic() - began))
            if status in (STOPPED, -signal.SIGINT):
                break
    finally:
        signal.signal(signal.SIGINT, old)
    print(f"\n=== {len(replays)} replays\n\n{table(replays, outcomes)}")
    return int(len(outcomes) < len(replays) or any(status for status, _ in outcomes))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
