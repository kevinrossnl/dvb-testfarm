# SPDX-License-Identifier: GPL-2.0-or-later
"""VDR in a container: a place where a test gives it lists of channels.

docs/vdr.md explains how to use it. No tuner is involved; it is about what VDR makes of a list.
"""

import re
import uuid
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from ..outcome import NoResult, Reason
from ..places.base import Place, Result
from ..systems import ProgramError, System
from .container import INSIDE, Container, build, folder_of, remove_all, trouble

CHANNELS = "/var/lib/vdr/channels.conf"
LOG = "/tmp/vdr.log"
PROGRAM = f"python3 {INSIDE}/vdr.py"
LIMIT = 90  # a bit more than the program in the container waits
STARTED = "VDR version "  # the first line of every start
REFUSED = re.compile(rf"ERROR: error in {re.escape(CHANNELS)}, line (\d+)")
OF_A_COUNTRY = re.compile(r"([a-z]{2})-.+\.conf")


class Vdr(System):
    name = "vdr"
    program = "vdr"
    start = f"{PROGRAM} start"
    stop = f"{PROGRAM} stop"

    def versions(self, ask):
        found = re.match(r"vdr \(([^/)]+)", ask("vdr --version"))
        return {"version": found[1]} if found else {}


@dataclass(frozen=True)
class Loaded:
    """What VDR made of the lists. Every channel is a line, as in channels.conf."""

    channels: list  # what it has now, in its order
    refused: list  # lines it cannot read: "line NUMBER: TEXT"
    left_out: list  # lines it can read and does not have, such as a second one of one channel
    changed: list  # channels that are written differently in the lists


def by_country(folder):
    """Return {country: [path, ...]} for the files CC-NAME.conf in a folder and below it."""
    found = {}
    for path in sorted(Path(folder).rglob("*.conf")):
        if match := OF_A_COUNTRY.fullmatch(path.name):
            found.setdefault(match[1], []).append(path)
    if not found:
        raise ValueError(f"there are no lists of a country, such as nl-NAME.conf, in {folder}")
    return dict(sorted(found.items()))


def compare(text, channels, log):
    """Return what VDR made of a channels.conf with this text, from its log."""
    lines = {number: line.strip() for number, line in enumerate(text.split("\n"), 1)}
    wrong = [int(number) for number in REFUSED.findall(log.rpartition(STARTED)[2])]
    refused = [f"line {number}: {lines.pop(number)}" for number in wrong]
    wanted = [line for line in lines.values() if line and not line.startswith(":")]
    return Loaded(channels, refused, less(wanted, channels), less(channels, wanted))


def less(some, others):
    """Return `some` without `others`. A line that is there twice has to be in both twice."""
    left, result = Counter(others), []
    for line in some:
        if left[line]:
            left[line] -= 1
        else:
            result.append(line)
    return result


def text_of(data):
    """Return bytes as text from which the same bytes can be made again."""
    return data.decode(errors="surrogateescape")


class VdrPlace(Place):
    receiver = False
    system = Vdr()
    settings = {"name": str}  # what the names of images and containers start with

    def __init__(self, device):
        super().__init__(device)
        self.name = device.settings.get("name", "dvb-testfarm-vdr")
        self.run_id = uuid.uuid4().hex
        self._used = False
        self._running = None

    @property
    def container(self):
        """The name of the container, for a service that starts beside it."""
        return self._running and self._running.name

    def prepare(self, needs, test):
        image = build(self.name, folder_of("docker/services/vdr"))
        self._used = True
        self._running = Container(self.name, self.run_id)
        self._running.start(image, options=["--network=none"])
        said = self._running.expect(1, LIMIT, "VDR")
        if said != "ready":
            raise trouble(f"VDR did not start: {said}")

    def health(self):
        return [] if self._running.alive else ["the container stopped"]

    def versions(self):
        return self.system.versions(lambda script: self.run(["sh", "-c", script]).stdout)

    # A container is used once, so there is no state to keep.

    def snapshot(self):
        return None

    def restore(self, before):
        pass

    def compare(self, before):
        return []

    def logs(self):
        return {"vdr": self.read(LOG).decode(errors="replace")}

    def release(self):
        running, self._running = self._running, None
        if running:
            running.remove()

    def close(self):
        if self._used:
            remove_all(self.run_id)

    # For the test

    def _execute(self, command, timeout, input=None):
        if self._running is None:
            raise NoResult(Reason.CONNECTION, "the container is gone")
        return self._running.execute(command, timeout, input)

    def run(self, command, timeout=30):
        done = self._execute(command, timeout)
        return Result(
            done.returncode,
            done.stdout.decode(errors="replace"),
            done.stderr.decode(errors="replace"),
        )

    def read(self, path):
        done = self._execute(["cat", "--", path], 30)
        if done.returncode:
            raise FileNotFoundError(done.stderr.decode(errors="replace").strip())
        return done.stdout

    def write(self, path, data):
        done = self._execute(["sh", "-c", 'cat >"$1"', "sh", path], 30, input=data)
        if done.returncode:
            raise OSError(done.stderr.decode(errors="replace").strip())

    def stop_program(self):
        """Stop VDR in the usual way. Harmless when it does not run."""
        self._control(self.system.stop, "did not stop")

    def start_program(self):
        """Start VDR, and wait until it has read its files and answers."""
        self._control(self.system.start, "did not start")

    def restart(self):
        self.stop_program()
        self.start_program()

    def _control(self, script, problem):
        done = self.run(["sh", "-c", script], LIMIT)
        if done.code:
            raise ProgramError(f"VDR {problem}: {done.stderr.strip()}")

    def svdrp(self, command):
        """Give VDR a command of SVDRP, such as "LSTC 1", and return the lines of its answer."""
        done = self._execute(["python3", f"{INSIDE}/vdr.py", "ask", command], LIMIT)
        if done.returncode:
            raise ProgramError(done.stderr.decode(errors="replace").strip())
        return text_of(done.stdout).split("\n")[:-1]

    def channels(self):
        """Return the channels that VDR has now, each as a line of channels.conf."""
        try:
            lines = self.svdrp("LSTC")
        except ProgramError as error:
            if str(error).startswith("550 "):  # no channels
                return []
            raise
        return [line.partition(" ")[2] for line in lines]

    def load(self, *lists):
        """Give VDR these lists, in this order, instead of the channels it has.

        A list is a path on this computer, or bytes. VDR reads them when it starts, so it is
        stopped first. Returns what it made of them, as `Loaded`.
        """
        if not lists:
            raise ValueError("give at least one list")
        parts = [one if isinstance(one, bytes) else Path(one).read_bytes() for one in lists]
        data = b"".join(part if part.endswith(b"\n") else part + b"\n" for part in parts)
        self.stop_program()
        self.write(CHANNELS, data)
        self.start_program()
        return compare(text_of(data), self.channels(), text_of(self.read(LOG)))
