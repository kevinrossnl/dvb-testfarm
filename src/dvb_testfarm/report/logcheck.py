# SPDX-License-Identifier: GPL-2.0-or-later
"""New errors in the logs of devices and containers, for the whole round.

An error in a log need not have anything to do with the test that ran, so the outcome of
the test stays as it is. It is the round that fails. See docs/logcheck.md.
"""

import json
import re
import socket
import subprocess
from dataclasses import dataclass, field

import pytest

from ..logs import NUMBER, Cleaner, findings
from ..outcome import NoResult
from ..places.pc import DOCKER_LIMIT, call, docker, last_lines
from ..state import match
from .cases import printable
from .known import reference_of
from .public import ADDRESS, COMMON, SHORTEST

DEVICES, CONTAINER = "devices", "docker:"
CONTAINER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
UNREADABLE = (NoResult, OSError, ValueError, subprocess.TimeoutExpired)
LOG = "docker"  # the name of the log of a container
# Of a container: which one it is, since when it runs, and how it ended.
ABOUT = (
    '{"id": {{json .Id}}, "host": {{json .Config.Hostname}},'
    ' "started": {{json .State.StartedAt}}, "running": {{json .State.Running}},'
    ' "code": {{json .State.ExitCode}}}'
)


@dataclass
class LogError:
    """One error, in the log of one device or container."""

    where: str  # the name of the device, or of the container
    log: str
    message: str
    count: int = 1
    reference: str = ""  # where a known one is described
    kind: str = ""
    model: str = ""

    def __str__(self):
        times = "" if self.count == 1 else f" ({self.count} times)"
        return f"{self.where}: {self.log}: {self.message}{times}"


@dataclass
class Result:
    errors: list = field(default_factory=list)
    unread: list = field(default_factory=list)  # logs that could not be read: (where, why)
    notes: list = field(default_factory=list)

    @property
    def new(self):
        return [error for error in self.errors if not error.reference]


class Container:
    """What a container prints from now on."""

    def __init__(self, name):
        self.name = name
        self.before = self._about()
        streams = self._read("--tail=1")
        self.last = max((moment for lines in streams for moment, _ in lines), default="")

    def _about(self):
        return json.loads(docker("inspect", "--type=container", f"--format={ABOUT}", self.name))

    def _read(self, *options):
        """Return the lines as (moment, text), for each of the two streams."""
        done = call("logs", "--timestamps", *options, self.name, limit=DOCKER_LIMIT)
        if done.returncode:
            raise OSError(last_lines(done.stderr))
        return [
            [line.partition(" ")[::2] for line in data.decode(errors="replace").split("\n") if line]
            for data in (done.stdout, done.stderr)
        ]

    def look(self):
        """Return the new text of each stream, what happened, and the names of its host.

        The streams stay apart: a line of one in the middle of an exception in the other
        would cut that in two.
        """
        now = self._about()
        same = now["id"] == self.before["id"]
        since = self.last if same else ""
        texts = [
            # docker also returns the line of that moment itself.
            printable("\n".join(text for moment, text in lines if moment > since))
            for lines in self._read(*([f"--since={since}"] if since else []))
        ]
        happened = []
        if not same:
            happened.append("was made again during the round")
        elif now["started"] != self.before["started"]:
            happened.append("was restarted during the round")
        if self.before["running"] and not now["running"]:
            happened.append(f"stopped during the round, with exit code {now['code']}")
        return texts, happened, {self.before["host"], now["host"]}


class LogCheck:
    """Collects the errors of a round. `asked` holds the values of --dut-logcheck."""

    def __init__(self, asked, known):
        self.devices = DEVICES in asked
        self.names = [
            name.removeprefix(CONTAINER) for name in dict.fromkeys(asked) if name != DEVICES
        ]
        for name in asked:
            container = name.startswith(CONTAINER) and name.removeprefix(CONTAINER)
            if name != DEVICES and not (container and CONTAINER_NAME.fullmatch(container)):
                raise pytest.UsageError(
                    f"--dut-logcheck: must be `{DEVICES}` or `{CONTAINER}NAME`, for a container"
                )
        self.known = known
        self.containers = []

    def start(self):
        """Remember where the logs of the containers are now."""
        for name in self.names:
            try:
                self.containers.append(Container(name))
            except UNREADABLE as error:
                raise pytest.UsageError(f"--dut-logcheck: {name}: {why(error)}") from None

    def finish(self, cases, devices):
        """Return the errors in the logs of these tests, and in those of the containers."""
        result, found = Result(), {}

        def add(where, logs, reference, **about):
            for one in findings(logs, reference):
                key = where, one.log, NUMBER.sub("0", one.message), one.reference
                if key in found:
                    found[key].count += one.count
                else:
                    found[key] = LogError(
                        where, one.log, one.message, one.count, one.reference, **about
                    )

        for case in cases if self.devices else ():
            for (where, prefix), logs in by_device(case).items():
                about = {
                    name: getattr(case, name) if not prefix else case.others.get(prefix + name, "")
                    for name in ("kind", "model", "image")
                }
                add(
                    where,
                    logs,
                    self._reference(case, about, devices.get(where)),
                    kind=about["kind"],
                    model=about["model"],
                )
        for container in self.containers:
            where = f"container {container.name}"
            try:
                texts, happened, hosts = container.look()
            except UNREADABLE as error:
                result.unread.append((where, why(error)))
                continue
            clean = Cleaner(private(devices.values()) | hosts).clean
            for text in texts:
                add(
                    where,
                    {LOG: clean(text)},
                    lambda log, message, name=container.name: reference_of(
                        log, message, self.known, container=name
                    ),
                )
            result.notes += [f"{where} {what}" for what in happened]
        result.errors = sorted(found.values(), key=lambda error: bool(error.reference))
        return result

    def _reference(self, case, about, device):
        # What the owner wrote with the device: "MESSAGE because REFERENCE".
        listed = [
            str(text).partition(" because ")[::2]
            for text in (device.settings.get("known_messages", ()) if device else ())
        ]

        def reference(log, message):
            if case.expected and message in "\n".join(case.messages):
                return case.reference or case.expected  # it is that failure itself
            for pattern, reason in listed:
                if match(message, pattern.strip()):
                    return reason.strip()
            return reference_of(log, message, self.known, **about)

        return reference


def by_device(case):
    """Return the logs of a test as {(device, start of its properties): {name: text}}."""
    other = case.others.get("other_place")
    result = {}
    for name, text in case.logs:
        if other and name.endswith(f" of {other}"):
            result.setdefault((other, "other_"), {})[name.removesuffix(f" of {other}")] = text
        else:
            result.setdefault((case.place, ""), {})[name] = text
    return result


def private(devices):
    """Return the words that the log of a container must not show."""
    words = {socket.gethostname()}
    for device in devices:
        words.update(map(str, device.settings.get("private_words", ())))
        if device.address:
            words.add(device.address)
            if not ADDRESS.fullmatch(device.address):
                words.add(device.address.partition(".")[0])
        if device.name != device.kind:
            words.add(device.name)
    return {word for word in words if len(word) >= SHORTEST and word.lower() not in COMMON}


def why(error):
    if isinstance(error, subprocess.TimeoutExpired):
        return f"docker took more than {DOCKER_LIMIT} s"  # its own text has the whole command
    return error.detail if isinstance(error, NoResult) else str(error) or type(error).__name__
