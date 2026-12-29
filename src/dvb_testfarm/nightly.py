# SPDX-License-Identifier: GPL-2.0-or-later
"""One round over several devices, in the order and with the slots of the queue.

    python -m dvb_testfarm.nightly run every-night
    python -m dvb_testfarm.nightly run --device test-receiver --device second-receiver
    python -m dvb_testfarm.nightly due --runner receivers

Every device gets a pytest of its own, and starts as soon as the queue gives it everything it
needs. Devices that share a source go one after another; the others do not wait for them. A
device that somebody else keeps using has no result, `busy`, and the rest goes on.

The outcome is one file, round.md, that says nothing about whose devices these are.
docs/nightly.md explains it.
"""

import argparse
import contextlib
import math
import re
import shutil
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ElementTree
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest

from . import supply
from .compat.models import read_models
from .config import load_config
from .lock import Keeper
from .outcome import NoResult, Outcome, Reason
from .queue import EXTEND, NO_RESULT, PRIORITIES, Queue, Slot, needs
from .schedule import WAIT, Plan, Planned, check_options, claim, default_queue, due, read_plan

PLAN = "rounds.yaml"
BY_HAND = "by-hand"
SUMMARY = "round.md"
FAILED = 1
WRONG = 2
POLL = 5  # seconds between two looks at the queue
TICK = 0.5  # seconds between two looks at the tests
LEASE = 15 * 60  # seconds that a slot stays when this program stops without a word
NOTHING_RAN = "nothing ran"
WAITS = "not finished"
LATER = (Reason.BUSY, Reason.POWER)  # the same round can go well later
# How JUnit XML says it, for a test itself and for what surrounds it.
WITHOUT = re.compile(r'(?:failed on \w+ with ")?(?:[\w.]*NoResult: )?no result: ([^:]+):')
HEAD = ("", "Device", "Outcome", "Passed", "Failed", "No result", "Skipped", "Minutes")


def now():
    return datetime.now(UTC)


# What pytest said


def read_outcome(path, code):
    """Return (outcome, reason, numbers) of one pytest, from its JUnit XML and exit code."""
    numbers, reasons = Counter(), []
    try:
        cases = list(ElementTree.parse(path).getroot().iter("testcase"))
    except (OSError, ElementTree.ParseError):  # it did not get that far
        reason = Reason.INTERRUPTED if code == pytest.ExitCode.INTERRUPTED else Reason.ERROR
        return Outcome.NO_RESULT, reason, numbers
    for case in cases:
        found = {part.tag: part for part in case}
        wrong = [part.get("message", "") for part in case if part.tag in ("failure", "error")]
        without = [match for text in wrong if (match := WITHOUT.match(text))]
        if len(without) < len(wrong):
            numbers[Outcome.FAILED] += 1
        elif without:
            numbers[Outcome.NO_RESULT] += 1
            reasons.append(without[0][1])
        elif "skipped" in found and found["skipped"].get("type") != "pytest.xfail":
            numbers[Outcome.SKIPPED] += 1
        else:
            numbers[Outcome.PASSED] += 1
    if code == pytest.ExitCode.INTERRUPTED and not numbers[Outcome.FAILED]:
        return Outcome.NO_RESULT, Reason.INTERRUPTED, numbers
    if code in (pytest.ExitCode.OK, pytest.ExitCode.NO_TESTS_COLLECTED):
        # A failure that is known does not count, so the exit code decides.
        if numbers[Outcome.PASSED] or numbers[Outcome.FAILED]:
            return Outcome.PASSED, "", numbers
        return Outcome.NO_RESULT, NOTHING_RAN, numbers
    if numbers[Outcome.FAILED]:
        return Outcome.FAILED, "", numbers
    if code != pytest.ExitCode.TESTS_FAILED:
        return Outcome.NO_RESULT, Reason.ERROR, numbers
    if reasons:
        known = [reason if reason in set(Reason) else Reason.ERROR for reason in reasons]
        # These are nobody's fault, so another reason goes first.
        return Outcome.NO_RESULT, min(known, key=lambda reason: reason in LATER), numbers
    return Outcome.FAILED, "", numbers  # such as a new error in the logs


# One device


class Turn(Slot):
    """A slot that is asked for now and then, instead of waiting for it."""

    def try_start(self):
        """Start if possible. Return who is in the way."""
        found = self.ask(start=True)
        if not found:
            self.keeper = Keeper(self._extend, self.lease / EXTEND)
        return found

    def leave(self):
        with contextlib.suppress(NoResult):
            self._leave()

    def why(self, found):
        return self._why(found)


class Member:
    """One device in a round."""

    def __init__(self, number, name, title, turn, command, folder):
        self.number = number
        self.name = name
        self.title = title  # says nothing about whose it is
        self.turn = turn
        self.command = command
        self.folder = folder
        self.waited = 0  # seconds, for somebody outside this round
        self.child = None
        self.began = None
        self.minutes = 0
        self.outcome = None
        self.reason = ""
        self.numbers = Counter()
        self.no_power = False  # stopped because of a power cut
        self.interrupted = False

    @property
    def disruptive(self):
        """Say whether it may be writing an image, so that it has to finish its test."""
        given = " ".join(self.command).replace("--dut-impact ", "--dut-impact=").split()
        found = [word for word in given if word.startswith("--dut-impact=")]
        return bool(found) and found[-1] == "--dut-impact=disruptive"

    def start(self):
        self.folder.mkdir(parents=True)
        self.began = time.monotonic()
        with (self.folder / "log.txt").open("wb") as log:
            # In a session of its own: Ctrl-C then comes from us, once. A second one would
            # stop pytest while it puts a receiver back.
            self.child = subprocess.Popen(
                [
                    *self.command,
                    f"--dut={self.name}",
                    f"--dut-report={self.folder}",
                    f"--junitxml={self.folder / 'junit.xml'}",
                ],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

    def interrupt(self):
        """Ctrl-C, once: a second one would stop pytest while it puts a device back."""
        if not self.interrupted:
            self.interrupted = True
            self.child.send_signal(signal.SIGINT)

    def end(self, code):
        self.minutes = math.ceil((time.monotonic() - self.began) / 60)
        self.outcome, self.reason, self.numbers = read_outcome(self.folder / "junit.xml", code)
        if self.no_power and self.reason == Reason.INTERRUPTED:
            self.reason = Reason.POWER
        try:
            self.turn.release()
        except NoResult as lost:
            say(f"{self.name}: {lost}")
            if self.outcome == Outcome.PASSED:
                self.outcome, self.reason = Outcome.NO_RESULT, lost.reason

    def give_up(self, reason):
        self.turn.leave()
        self.outcome, self.reason = Outcome.NO_RESULT, reason

    @property
    def verdict(self):
        if self.outcome is None:
            return WAITS
        return f"{self.outcome}: {self.reason}" if self.reason else str(self.outcome)

    @property
    def row(self):
        kinds = (Outcome.PASSED, Outcome.FAILED, Outcome.NO_RESULT, Outcome.SKIPPED)
        numbers = [str(self.numbers[kind]) for kind in kinds]
        return (str(self.number), self.title, self.verdict, *numbers, str(self.minutes))


def check_folder(folder):
    """Refuse a folder with something else in it: a new round empties it."""
    if folder.exists() and not (folder / SUMMARY).is_file():
        raise pytest.UsageError(f"{folder} is not the outcome of a round; choose another --out")


def say(text):
    print(f"{now():%H:%M:%S} {text}", flush=True)


def public_title(device):
    """Return what a device is. Its name, address and a model of your own are left out."""
    model = read_models().get(device.model)
    return model.title if model else device.kind


# The round


class Round:
    def __init__(self, plan, planned, devices, config, out, more=()):
        """`devices` is what devices.yaml says, by name."""
        self.folder = Path(out).absolute() / planned.name
        self.wait = planned.wait
        self.stopped = False
        self.started = now()
        self.supply = supply.Watch(supply.load(plan.supply)) if plan.supply else None
        self.waits_for_power = False
        queue = Queue(plan.queue)
        command = [sys.executable, "-m", "pytest", *planned.options, *more]
        command.append(f"--dut-config={Path(config).absolute()}")
        if plan.supply:
            command.append(f"--dut-supply={plan.supply}")
        self.members = [
            Member(
                number,
                name,
                public_title(devices[name]),
                Turn(queue, needs(plan.needs(name)), planned.name, planned.priority, 0, LEASE),
                command,
                self.folder / str(number),
            )
            for number, name in enumerate(planned.devices, 1)
        ]

    def write(self):
        """Write round.md. It is there from the begin, so a round that was cut off shows."""
        lines = [
            f"# Round of {self.started:%Y-%m-%d %H:%M} UTC",
            "",
            *("| " + " | ".join(cells) + " |" for cells in (HEAD, ["---"] * len(HEAD))),
            *("| " + " | ".join(member.row) + " |" for member in self.members),
        ]
        new = self.folder / f"{SUMMARY}.new"
        new.write_text("\n".join(lines) + "\n", encoding="utf-8")
        new.replace(self.folder / SUMMARY)

    def stop(self, *_):
        self.stopped = True

    def run(self):
        """Do the round, and return its exit code."""
        shutil.rmtree(self.folder, ignore_errors=True)  # an old outcome is not a new one
        self.folder.mkdir(parents=True)
        self.write()
        before = {
            number: signal.signal(number, self.stop) for number in (signal.SIGINT, signal.SIGTERM)
        }
        try:
            self._work()
        finally:
            for number, handler in before.items():
                signal.signal(number, handler)
            for member in self.members:
                if member.outcome is None and member.child is None:
                    member.turn.leave()
        print((self.folder / SUMMARY).read_text(encoding="utf-8"), flush=True)
        return self.code

    def _work(self):
        looked = None
        look = True
        told = False
        while any(member.outcome is None for member in self.members):
            if self.stopped and not told:
                told = True
                self._tell()
            for member in self.members:
                if member.child and member.outcome is None:
                    if (code := member.child.poll()) is not None:
                        member.end(code)
                        look = True  # somebody may go now
                        self._done(member)
            moment = time.monotonic()
            if look or moment - looked >= POLL:
                passed = 0 if looked is None else moment - looked
                looked, look = moment, False
                self._look_at_power()
                for member in self.members:
                    if member.child is None and member.outcome is None:
                        if not self.waits_for_power:
                            self._look(member, passed)
            time.sleep(TICK)

    def _look_at_power(self):
        """Begin nothing during a power cut, and stop when it takes too long."""
        if not self.supply:
            return
        state = self.supply.look()
        before, self.waits_for_power = self.waits_for_power, state.kind == supply.BATTERY
        if self.waits_for_power != before:
            say(f"power: {state}")
        if not self.supply.stop(state):
            return
        for member in self.members:
            if member.outcome is not None or member.no_power:
                continue
            member.no_power = True
            if member.child is None:
                member.give_up(Reason.POWER)
                self._done(member)
            elif member.disruptive:
                say(f"{member.name}: power cut; it finishes this test, and begins no other")
            else:
                say(f"{member.name}: power cut; it stops, and the device is put back first")
                member.interrupt()

    def _tell(self):
        say("stopping; every device that is busy is put back first")
        for member in self.members:
            if member.child is None and member.outcome is None:
                member.give_up(Reason.INTERRUPTED)
                self._done(member)
            elif member.outcome is None:
                member.interrupt()

    def _look(self, member, passed):
        """Start a device if the queue lets it. `passed` is the time since the last look."""
        ours = {each.turn.ticket.id for each in self.members}
        try:
            found = member.turn.try_start()
        except NoResult as error:
            say(f"{member.name}: {error}")
            member.give_up(error.reason)
            self._done(member)
            return
        if not found:
            if member.turn.remark:
                say(f"{member.name}: {member.turn.remark}")
            say(f"{member.name}: starts")
            member.start()
            return
        # Only somebody else can be a reason to give up.
        others = [(source, one) for source, one in found if one.id not in ours]
        if others:
            member.waited += passed
            if member.waited >= self.wait:
                say(f"{member.name}: no result: busy: {member.turn.why(others)}")
                member.give_up(Reason.BUSY)
                self._done(member)

    def _done(self, member):
        self.write()
        say(f"{member.name}: {member.verdict}")
        log = member.folder / "log.txt"
        if log.exists() and member.outcome != Outcome.PASSED:
            print(log.read_text(encoding="utf-8", errors="replace"), flush=True)

    @property
    def code(self):
        """1: look at it. 75: only `busy` or a power cut, so try again later."""
        if all(member.outcome == Outcome.PASSED for member in self.members):
            return 0
        later = all(
            member.outcome == Outcome.PASSED or member.reason in LATER for member in self.members
        )
        return NO_RESULT if later else FAILED


# The command


def listed(plan):
    lines = []
    for one in plan.rounds:
        cells = [one.name, ",".join(one.devices), "by hand", "", "", ""]
        if when := one.schedule:
            crons = ", ".join(f'"{line}"' for line in when.crons(now()))
            state = "on" if when.enabled else "off"
            cells[2:] = [when.text, when.runner, state, f"cron: {crons}"]
        lines.append(cells)
    widths = [max(map(len, column)) for column in zip(*lines, strict=True)]
    return [
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in lines
    ]


def the_round(given, plan):
    """Return the round that the command line asks for."""
    if given.round:
        found = next((one for one in plan.rounds if one.name == given.round), None)
        if not found:
            raise pytest.UsageError(f"{given.plan}: there is no round {given.round}")
        return found
    if len(set(given.device)) != len(given.device):
        raise pytest.UsageError("a device is there twice")
    return Planned(BY_HAND, tuple(given.device), priority=given.priority or "low", wait=given.wait)


def parse(arguments):
    parser = argparse.ArgumentParser(
        prog="python -m dvb_testfarm.nightly",
        description="One round over several devices, in the order of the queue.",
        allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="action", required=True)
    run = commands.add_parser("run", help="do a round now", allow_abbrev=False)
    run.add_argument("round", nargs="?", help=f"a round of {PLAN}")
    run.add_argument("--device", action="append", metavar="NAME", help="do these instead")
    run.add_argument("--priority", choices=PRIORITIES, help="with --device (default: low)")
    run.add_argument(
        "--wait", type=float, metavar="SECONDS", help=f"with --device (default: {WAIT})"
    )
    late = commands.add_parser("due", help="do the rounds of this moment", allow_abbrev=False)
    late.add_argument("--runner", required=True, metavar="LABEL", help="only rounds of this one")
    late.add_argument("--late", type=float, default=60, metavar="MINUTES")
    show = commands.add_parser("list", help="show the rounds", allow_abbrev=False)
    for command in (run, late, show):
        command.add_argument("--plan", metavar="FILE", help=f"default: {PLAN}")
    for command in (run, late):
        command.add_argument("--dut-config", default="devices.yaml", metavar="FILE")
        command.add_argument("--out", default="out", metavar="FOLDER")
    arguments = list(sys.argv[1:] if arguments is None else arguments)
    more = []
    if "--" in arguments:
        at = arguments.index("--")
        arguments, more = arguments[:at], arguments[at + 1 :]
    given = parser.parse_args(arguments)
    if given.action == "run":
        if bool(given.round) == bool(given.device):
            run.error("name a round or --device, not both")
        if given.round and (given.priority or given.wait is not None):
            run.error(f"--priority and --wait of a round are in {PLAN}")
        if given.wait is None:
            given.wait = WAIT
        if not given.wait >= 0:
            run.error("--wait must be 0 or more")
    elif more:
        parser.error(f"the options of pytest are in {PLAN}")
    return given, check_options(more)


def main(arguments=None):
    try:
        given, more = parse(arguments)
        path = Path(given.plan or PLAN)
        if given.action == "run" and given.device and not given.plan and not path.exists():
            plan = Plan(default_queue(), {})
        else:
            plan = read_plan(path)
        if given.action == "list":
            print("\n".join(listed(plan)) or "no rounds")
            return 0
        chosen = [the_round(given, plan)] if given.action == "run" else []
        if given.action == "due":
            moments = due(plan, given.runner, now(), given.late)
            chosen = [one for one, _ in moments]
        config = load_config(given.dut_config)
        devices = {device.name: device for device in config.devices}
        for name in (name for one in chosen for name in one.devices):
            if name not in devices:
                raise pytest.UsageError(f"{name} is not in {given.dut_config}")
        for one in chosen:
            check_folder(Path(given.out) / one.name)
        if plan.supply:
            supply.load(plan.supply)
    except pytest.UsageError as error:
        print(f"error: {str(error).removeprefix('devices.yaml: the options: ')}", file=sys.stderr)
        return WRONG
    if given.action == "due":
        chosen = [one for one, moment in moments if claim(plan, one, moment)]
        if not chosen:
            print("no round is due")
    codes = []
    for one in chosen:
        round = Round(plan, one, devices, given.dut_config, given.out, more)
        codes.append(round.run())
        if round.stopped:
            break
    return next((code for code in (FAILED, NO_RESULT) if code in codes), 0)


if __name__ == "__main__":
    sys.exit(main())
