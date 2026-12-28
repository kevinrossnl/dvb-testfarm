# SPDX-License-Identifier: GPL-2.0-or-later
"""A queue for whatever only one round can use at a time, such as a dish.

A round asks for one or more sources and gets a slot on all of them together, with its
name and an end time. The slot is extended while the round runs, and expires by itself
when it stops halfway. Who has to wait gets a place in the queue: the priority decides,
and then who asked first.

The queue is one file in a folder that everybody who shares the sources can reach. It is
only changed while holding a lock on a second file, which the operating system lets go of
when a program ends, however it ends. That makes "look and then change" one step.
"""

import argparse
import contextlib
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .lock import Keeper, printable
from .outcome import NoResult, Reason
from .places.receiver import default_owner
from .rounds import lock_file

NAME = "queue.json"
FORMAT = 1
MOUNTS = Path("/proc/mounts")
IN_MEMORY = ("tmpfs", "ramfs", "devtmpfs")
POLL = 5  # seconds between two looks at the queue
WAITING = 30  # seconds that a place in the queue stays without a look
MARGIN = 60  # seconds that the clocks of two computers may differ
PATIENCE = 10  # seconds that another program may need to change the file
EXTEND = 3  # how many times a slot is extended before it would expire
NO_RESULT = 75  # EX_TEMPFAIL: try again later; pytest itself never ends with it
NOT_FOUND = 127  # as a shell says it
FORGET = 24 * 3600  # seconds after which an expired slot is removed
PRIORITIES = ("high", "normal", "low")
SHARED = ":shared"
SOURCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def needs(sources):
    """Return {name: shared} for sources such as `dish` and `docker:shared`."""
    found = {}
    for text in sources:
        name = text.removesuffix(SHARED)
        if not SOURCE.fullmatch(name):
            raise ValueError(f"{text!r} is not the name of a source, with or without {SHARED}")
        if name in found:
            raise ValueError(f"the source {name} is there twice")
        found[name] = text.endswith(SHARED)
    if not found:
        raise ValueError("a round needs at least one source")
    return found


def now():
    return time.time()


@dataclass
class Ticket:
    """One round in the queue. The times are in seconds since 1970."""

    id: str
    name: str
    sources: dict  # {name: shared}
    priority: str
    number: int  # in the order of asking
    asked: float
    begin: float | None  # None: it waits
    end: float  # nobody has to mind it after this

    @property
    def expired(self):
        return now() > self.end + MARGIN

    @property
    def order(self):
        return PRIORITIES.index(self.priority), self.number

    def clash(self, other):
        """Return the sources that these two cannot have at the same time."""
        both = self.sources.keys() & other.sources.keys()
        return {name for name in both if not (self.sources[name] and other.sources[name])}


def obstacles(tickets):
    """Return {id: [(source, ticket that is in the way)]} for every round that waits.

    One that waits may be passed by a later one, but only when it waits for a source that
    the later one leaves alone. Otherwise those who share a source could keep somebody who
    wants it alone waiting forever.
    """
    using = [one for one in tickets if one.begin is not None]
    waiting = []
    found = {}
    for ticket in sorted((one for one in tickets if one.begin is None), key=lambda one: one.order):
        ahead = using + [
            one
            for one in waiting
            if not {source for source, _ in found[one.id]} - ticket.sources.keys()
        ]
        found[ticket.id] = [(source, one) for one in ahead for source in sorted(ticket.clash(one))]
        # One that may start now is as good as running for those behind it.
        (waiting if found[ticket.id] else using).append(ticket)
    return found


def may_start(tickets):
    """Return the rounds that wait and may start now, in the order of the queue."""
    found = obstacles(tickets)
    free = [one for one in tickets if one.begin is None and not found[one.id]]
    return sorted(free, key=lambda one: one.order)


@dataclass
class Contents:
    number: int = 0  # the last one that was given out
    tickets: list = field(default_factory=list)

    def find(self, id):
        return next((one for one in self.tickets if one.id == id), None)

    @property
    def current(self):
        return [one for one in self.tickets if not one.expired]


class Queue:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.path = self.folder / NAME

    def _refuse(self, why):
        return NoResult(Reason.ERROR, f"the queue in {self.folder} cannot be used: {why}", False)

    def _check_place(self):
        """Refuse a folder in memory: after a restart nobody would know who had a slot."""
        try:
            lines = MOUNTS.read_text().splitlines()
        except OSError:  # not Linux
            return
        folder, longest, kind = self.folder.resolve(), -1, ""
        for line in lines:
            _, point, fstype, *_ = line.split(" ")
            point = Path(re.sub(r"\\([0-7]{3})", lambda code: chr(int(code[1], 8)), point))
            if folder.is_relative_to(point) and len(point.parts) >= longest:
                longest, kind = len(point.parts), fstype  # the last one is on top
        if kind in IN_MEMORY:
            raise self._refuse("what is there does not survive a restart")

    def read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data["format"] != FORMAT:
                raise ValueError
            return Contents(data["number"], [Ticket(**one) for one in data["tickets"]])
        except FileNotFoundError:
            return Contents()
        except OSError as error:
            raise self._refuse(error.strerror) from error
        except (KeyError, TypeError, ValueError) as error:
            raise self._refuse(
                f"its file cannot be read; if nobody uses the queue, remove {self.path}"
            ) from error

    @contextlib.contextmanager
    def change(self):
        """Give the contents, and write them down afterwards. Nobody comes in between."""
        self._check_place()
        limit = time.monotonic() + PATIENCE
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            file = (self.folder / f"{NAME}.lock").open("a")
        except OSError as error:
            raise self._refuse(error.strerror) from error
        with file:
            while True:
                try:
                    lock_file(file)
                    break
                except OSError as error:
                    if time.monotonic() > limit:
                        raise self._refuse(f"no lock on {file.name}: {error.strerror}") from error
                time.sleep(0.02)
            contents = self.read()
            yield contents
            try:
                self._write(contents)
            except OSError as error:
                raise self._refuse(error.strerror) from error

    def _write(self, contents):
        """Replace the file in one step, so that it is whole after a power cut."""
        data = {
            "format": FORMAT,
            "number": contents.number,
            "tickets": [asdict(one) for one in contents.tickets],
        }
        new = self.path.with_suffix(".new")
        with new.open("w", encoding="utf-8") as file:
            json.dump(data, file, indent=2)
            file.flush()
            os.fsync(file.fileno())
        new.replace(self.path)

    def tickets(self):
        """Return who has a slot, and then who waits, in the order of the queue."""
        tickets = self.read().current
        using = [one for one in tickets if one.begin is not None]
        waiting = [one for one in tickets if one.begin is None]
        return sorted(using, key=lambda one: (one.begin, one.number)) + sorted(
            waiting, key=lambda one: one.order
        )

    def slot(self, *sources, name, priority="normal", wait=0, minutes=15):
        """Return a slot on all these sources together, to use with `with`.

        It waits at most `wait` seconds, and then there is no result: busy. `minutes` is how
        long the slot stays when this program stops without a word.
        """
        return Slot(self, needs(sources), name, priority, wait, minutes * 60)


class Slot:
    def __init__(self, queue, sources, name, priority, wait, lease):
        if priority not in PRIORITIES:
            raise ValueError(f"the priority {priority!r} is not one of: {', '.join(PRIORITIES)}")
        if not (lease > 0 and math.isfinite(lease)):
            raise ValueError("the minutes must be more than 0")
        if not wait >= 0:
            raise ValueError("the seconds to wait must be 0 or more")
        self.queue = queue
        self.wait = wait
        self.lease = lease
        self.remark = None  # what whoever reads the result has to know
        self.keeper = None
        self.lost = False
        self.ticket = Ticket(
            id=uuid.uuid4().hex,
            name=printable(name) or "somebody",
            sources=sources,
            priority=priority,
            number=0,  # it gets one when it asks
            asked=0,
            begin=None,
            end=0,
        )

    def ask(self, start=False):
        """Take a place in the queue, or keep it. Return who is in the way."""
        with self.queue.change() as contents:
            if not self.ticket.number:
                contents.number += 1
                self.ticket.number = contents.number
                self.ticket.asked = now()
            self.ticket.end = now() + WAITING
            others = [one for one in contents.tickets if one.id != self.ticket.id]
            # An expired slot stays until somebody takes it over. So when it is gone, its
            # round knows that it was not alone.
            contents.tickets = [
                one
                for one in others
                if not one.expired or (one.begin is not None and now() < one.end + FORGET)
            ]
            contents.tickets.append(self.ticket)
            found = obstacles(contents.current)[self.ticket.id]
            if start and not found:
                self._start(contents)
        return found

    def _start(self, contents):
        remarks = []
        for one in list(contents.tickets):
            if one.begin is None or not (sources := self.ticket.clash(one)):
                continue
            contents.tickets.remove(one)
            remarks.append(
                f"a round of {one.name} was never finished; its slot on"
                f" {', '.join(sorted(sources))} had expired"
            )
        self.remark = "; ".join(remarks) or None
        self.ticket.begin = now()
        self.ticket.end = now() + self.lease

    def acquire(self):
        limit = time.monotonic() + self.wait
        try:
            while found := self.ask(start=True):
                left = limit - time.monotonic()
                if left <= 0:
                    raise NoResult(Reason.BUSY, self._why(found))
                time.sleep(min(POLL, left))
        except BaseException:
            with contextlib.suppress(NoResult):
                self._leave()
            raise
        self.keeper = Keeper(self._extend, self.lease / EXTEND)

    @staticmethod
    def _why(found):
        source, other = found[0]
        if other.begin is None:
            return f"{other.name} goes first for {source}"
        until = time.strftime("%H:%M", time.gmtime(other.end))
        return f"{source} is used by {other.name} until {until} UTC"

    def _leave(self):
        """Remove our ticket. Return whether it was still there."""
        with self.queue.change() as contents:
            mine = contents.find(self.ticket.id)
            if mine:
                contents.tickets.remove(mine)
        return mine is not None

    def _extend(self):
        with self.queue.change() as contents:
            mine = contents.find(self.ticket.id)
            if mine:
                mine.end = now() + self.lease
            else:
                self.lost = True

    def _was_lost(self):
        return NoResult(
            Reason.BUSY,
            "the slot was lost during the round, so somebody else may have used"
            f" {', '.join(self.ticket.sources)}",
            repeat=False,
        )

    def confirm(self):
        """Raise `busy` when the slot was lost. If not, extend it.

        For the moment before something that would disturb somebody else. A slot expires
        when this computer slept for a while, and the round does not know that.
        """
        self._extend()
        if self.lost:
            raise self._was_lost()

    def release(self):
        """Give the slot back. Raises `busy` when it was lost: the round was not alone."""
        if self.keeper:
            self.keeper.stop()
            self.keeper = None
        if not self._leave():
            raise self._was_lost()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, kind, error, trace):
        try:
            self.release()
        except NoResult as lost:
            if error is None:
                raise
            error.add_note(str(lost))


def run(slot, command):
    """Run a command in a slot, and return its exit code."""
    child = None

    def stop(number, frame):
        if child is None:
            raise SystemExit(128 + number)  # gives our place in the queue back
        child.send_signal(number)

    before = signal.signal(signal.SIGTERM, stop)
    try:
        with slot:
            if slot.remark:
                print(slot.remark, file=sys.stderr, flush=True)
            try:
                child = subprocess.Popen(command)
            except OSError as error:
                print(f"error: {command[0]}: {error.strerror}", file=sys.stderr)
                return NOT_FOUND
            while True:
                try:
                    code = child.wait()
                    break
                except KeyboardInterrupt:  # the command got it too; let it clean up
                    pass
    except NoResult as lost:
        if child is None or not code:
            raise
        print(lost, file=sys.stderr)
    finally:
        signal.signal(signal.SIGTERM, before)
    return code if code >= 0 else 128 - code


def overview(tickets):
    """Return the queue as data, for a program that shows it."""
    in_the_way = obstacles(tickets)
    return [
        {
            "number": one.number,
            "name": one.name,
            "state": "runs" if one.begin else "waits" if in_the_way[one.id] else "next",
            "priority": one.priority,
            "sources": one.sources,
            "asked": int(one.asked),
            "begin": int(one.begin) if one.begin else None,
            "end": int(one.end) if one.begin else None,
            "waits_for": sorted({other.number for _, other in in_the_way.get(one.id, ())}),
        }
        for one in tickets
    ]


def table(rows):
    names = {row["number"]: row["name"] for row in rows}
    lines = []
    for row in rows:
        sources = ",".join(name + SHARED * shared for name, shared in row["sources"].items())
        more = ""
        if row["begin"]:
            more = time.strftime("until %H:%M UTC", time.gmtime(row["end"]))
        elif row["waits_for"]:
            more = f"for {', '.join(names[number] for number in row['waits_for'])}"
        cells = (str(row["number"]), row["state"], row["priority"], sources, row["name"], more)
        lines.append(cells)
    widths = [max(map(len, column)) for column in zip(*lines, strict=True)]
    return [
        "  ".join(cell.ljust(width) for cell, width in zip(line, widths, strict=True)).rstrip()
        for line in lines
    ]


def main(arguments=None):
    parser = argparse.ArgumentParser(
        prog="python -m dvb_testfarm.queue",
        description="Let one round at a time use a source, in the order of a queue.",
        allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="action", required=True)
    one = commands.add_parser("run", help="run a command in a slot", allow_abbrev=False)
    one.add_argument("--source", action="append", required=True, metavar="NAME")
    one.add_argument("--name", help="who others see when they wait; default: your login")
    one.add_argument("--priority", choices=PRIORITIES, default="normal")
    one.add_argument("--wait", type=float, default=600, metavar="SECONDS")
    one.add_argument("--minutes", type=float, default=15)
    one.add_argument("command", nargs="+", metavar="COMMAND", help="after --")
    many = commands.add_parser("list", help="show the queue", allow_abbrev=False)
    many.add_argument("--json", action="store_true")
    for command in (one, many):
        command.add_argument("--folder", required=True, help="where the queue is")
    given = parser.parse_args(arguments)
    queue = Queue(given.folder)
    try:
        if given.action == "list":
            rows = overview(queue.tickets())
            if given.json:
                print(json.dumps(rows, indent=2))
            else:
                print("\n".join(table(rows)) or "nobody")
            return 0
        try:
            slot = queue.slot(
                *given.source,
                name=given.name or default_owner(),
                priority=given.priority,
                wait=given.wait,
                minutes=given.minutes,
            )
        except ValueError as error:
            one.error(str(error))
        return run(slot, given.command)
    except NoResult as error:
        print(error, file=sys.stderr)
        return NO_RESULT


if __name__ == "__main__":
    sys.exit(main())
