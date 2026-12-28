# SPDX-License-Identifier: GPL-2.0-or-later
"""A place of your own: a container with the program that you test."""

import uuid
from pathlib import Path

from dvb_testfarm.containers import Container, build, trouble
from dvb_testfarm.places.base import Place, Result

RECIPE = Path(__file__).parent / "recipe"


class GreeterPlace(Place):
    receiver = False  # nobody watches television with it
    running = None

    def properties(self):  # what a test can ask for
        return {"greeter": True}

    def prepare(self, needs, test):
        image = build("greeter", RECIPE)
        self.running = Container("greeter", uuid.uuid4().hex)
        self.running.start(image, options=["--network=none"])
        if self.running.expect(1, 60, "the greeter") != "ready":
            raise trouble("the greeter did not start")

    @property
    def container(self):  # so that a service can start beside it
        return self.running and self.running.name

    def health(self):
        return [] if self.running.alive else ["the container stopped"]

    def run(self, command, timeout=30):
        done = self.running.execute(command, timeout)
        return Result(done.returncode, done.stdout.decode(), done.stderr.decode())

    def release(self):
        if self.running:
            self.running.remove()
        self.running = None

    # Every test gets a new container, so there is nothing to put back.

    def snapshot(self):
        return None

    def restore(self, before):
        pass

    def compare(self, before):
        return []
