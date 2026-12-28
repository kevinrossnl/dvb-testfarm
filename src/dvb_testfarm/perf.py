# SPDX-License-Identifier: GPL-2.0-or-later
"""Measure how long something takes, before and after a change. See docs/perf.md.

timing = Timing("open the menu")
timing.before(open_menu)
install_the_change()
timing.after(open_menu)
timing.check(slower=0.2)
"""

import statistics
from pathlib import PurePosixPath
from time import perf_counter as clock

from .report import evidence
from .report.texts import measured, number

RUNS = 5
# The device reads its own clock, in hundredths of a second, around the command.
SCRIPT = """\
read -r start rest </proc/uptime
"$@" >/dev/null || exit
read -r end rest </proc/uptime
echo "$start $end"
"""


class Seconds(float):
    """A time that an action measured itself. `Timing` uses it instead of its own clock."""


def on_device(dut, command, timeout=60):
    """Run a command on the device and return how long it took there, as `Seconds`.

    The device measures, so the time of the connection does not count. A command that
    fails is an OSError: how long a failure takes says nothing.
    """
    words = [str(word) for word in command]
    dut.check_allowed(PurePosixPath(words[0]).name)  # the place itself only sees `sh`
    done = dut.run(["sh", "-c", SCRIPT, "sh", *words], timeout=timeout)
    if done.code:
        raise OSError(f"{words[0]} failed with exit code {done.code}: {done.stderr.strip()}")
    start, end = map(float, done.stdout.split())
    return Seconds(end - start)


class Timing:
    """The times of one action, before a change and after it."""

    def __init__(self, name):
        self.name = name
        self.times = {}

    def before(self, action, runs=RUNS, warm_up=1, reset=None):
        """Measure the action, a function without arguments, before the change.

        runs      how many times count
        warm_up   how many runs come first and do not count
        reset     what to do before every run, outside the time
        """
        self.times = {"before": measure(action, runs, warm_up, reset)}

    def after(self, action, runs=RUNS, warm_up=1, reset=None):
        """Measure it again, after the change, and put both in the report."""
        if "before" not in self.times:
            raise RuntimeError(f"{self.name}: measure `before` first")
        self.times["after"] = measure(action, runs, warm_up, reset)
        evidence.measure(self.name, **self.times, unit="s")

    @property
    def change(self):
        """How much longer it takes, as a share: 0.1 is 10% slower, -0.5 is twice as fast."""
        if len(self.times) < 2:
            raise RuntimeError(f"{self.name}: measure `before` and `after` first")
        before, after = (statistics.median(self.times[side]) for side in ("before", "after"))
        if not before:
            raise ValueError(f"{self.name}: took no time before, so there is no share to give")
        return after / before - 1

    def check(self, slower):
        """Fail when it became slower than this share, such as 0.2 for 20%.

        As long as the times before and after overlap it can be chance, and this passes.
        """
        if slower < 0:
            raise ValueError("`slower` must be 0 or more")
        change = self.change
        before, after = self.times["before"], self.times["after"]
        if min(len(before), len(after)) < 2:
            raise ValueError(f"{self.name}: this needs at least 2 runs before and after")
        if change > slower and min(after) > max(before):
            found = measured({"name": self.name, "unit": "s", **self.times})
            raise AssertionError(
                f"{self.name} became slower: {found['before']} before, {found['after']} after,"
                f" {found['difference']}; at most {number(slower * 100)}% is allowed"
            )


def measure(action, runs, warm_up, reset):
    if runs < 1 or warm_up < 0:
        raise ValueError("`runs` must be 1 or more, and `warm_up` 0 or more")
    times = []
    for _ in range(warm_up + runs):
        if reset:
            reset()
        start = clock()
        answer = action()
        took = clock() - start
        times.append(float(answer) if isinstance(answer, Seconds) else took)
    return times[warm_up:]
