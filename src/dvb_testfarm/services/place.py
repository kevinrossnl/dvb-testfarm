# SPDX-License-Identifier: GPL-2.0-or-later
"""What places with one program in a container have in common.

Every test gets a new container, so there is no state to keep.
"""

import uuid

from ..outcome import NoResult, Reason
from ..places.base import Place, Result
from .container import Container, build, folder_of, remove_all, trouble


class ContainerPlace(Place):
    receiver = False
    settings = {"name": str}  # what the names of images and containers start with

    title = ""  # the program, in messages
    recipe = ""  # the folder with the Dockerfile
    log = ""  # its log, in the container
    limit = 90  # seconds to start

    def __init__(self, device):
        super().__init__(device)
        self.name = device.settings.get("name", f"dvb-testfarm-{device.kind}")
        self.run_id = uuid.uuid4().hex
        self._used = False
        self._running = None

    @property
    def container(self):
        """The name of the container, for a service that starts beside it."""
        return self._running and self._running.name

    def start_with(self):
        """Return the command, empty for that of the Dockerfile, and more options for docker."""
        return (), ["--network=none"]

    def prepare(self, needs, test):
        image = build(self.name, folder_of(self.recipe))
        command, options = self.start_with()
        self._used = True
        self._running = Container(self.name, self.run_id)
        self._running.start(image, *command, options=options)
        said = self._running.expect(1, self.limit, self.title)
        if said != "ready":
            raise trouble(f"{self.title} did not start: {said}")

    def health(self):
        return [] if self._running.alive else ["the container stopped"]

    def versions(self):
        return self.system.versions(lambda script: self.run(["sh", "-c", script]).stdout)

    def snapshot(self):
        return None

    def restore(self, before):
        pass

    def compare(self, before):
        return []

    def logs(self):
        return {self.device.kind: self.read(self.log).decode(errors="replace")}

    def release(self):
        running, self._running = self._running, None
        if running:
            running.remove()

    def close(self):
        if self._used:
            remove_all(self.run_id)

    # For the test

    def execute(self, command, timeout, input=None):
        if self._running is None:
            raise NoResult(Reason.CONNECTION, "the container is gone")
        return self._running.execute(command, timeout, input)

    def run(self, command, timeout=30):
        done = self.execute(command, timeout)
        return Result(
            done.returncode,
            done.stdout.decode(errors="replace"),
            done.stderr.decode(errors="replace"),
        )

    def read(self, path):
        done = self.execute(["cat", "--", path], 30)
        if done.returncode:
            raise FileNotFoundError(done.stderr.decode(errors="replace").strip())
        return done.stdout

    def write(self, path, data):
        done = self.execute(["sh", "-c", 'cat >"$1"', "sh", path], 30, input=data)
        if done.returncode:
            raise OSError(done.stderr.decode(errors="replace").strip())
