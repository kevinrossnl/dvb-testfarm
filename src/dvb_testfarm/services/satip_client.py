# SPDX-License-Identifier: GPL-2.0-or-later
"""satip-client on the pc: the program that turns a SAT>IP server into a tuner.

On a receiver it needs a virtual tuner, a driver in the kernel. Here a small
library takes the place of that driver, so no kernel and no enigma2 is involved.
Start the server with `services.start("satip", beside=dut)`.
"""

import json
import re
import uuid

from ..outcome import NoResult, Reason
from ..places.base import Place, Result
from .container import INSIDE, Container, build, folder_of, remove_all, trouble

COMMIT = "satip-client.commit"
DEFAULT_COMMIT = "f54c2d08084151b9ddd119ea540e42779df7dc88"
REVISION = re.compile(r"[0-9a-f]{7,40}(\^|~[0-9]{1,4})?")
START_LIMIT = 60


class SatipClientPlace(Place):
    receiver = False
    settings = {"name": str}  # what the names of images and containers start with

    def __init__(self, device):
        super().__init__(device)
        self.name = device.settings.get("name", "dvb-testfarm-satip-client")
        self.run_id = uuid.uuid4().hex
        self._used = False
        self._running = self._commit = None

    @property
    def container(self):
        """The name of the container, for a service that starts beside it."""
        return self._running and self._running.name

    def properties(self):
        return {"satip-client": True, COMMIT: DEFAULT_COMMIT}

    def has(self, need):
        if need.name == COMMIT and need.sign == "=":
            return bool(REVISION.fullmatch(need.value))
        return super().has(need)

    def prepare(self, needs, test):
        wanted = {need.value for need in needs.must if need.name == COMMIT and need.sign == "="}
        if len(wanted) > 1:
            raise trouble(f"the test asks for more than one commit: {', '.join(sorted(wanted))}")
        revision = wanted.pop() if wanted else DEFAULT_COMMIT
        recipe = folder_of("docker/services/satip-client")
        image = build(self.name, recipe, arguments=(f"REVISION={revision}",))
        self._used = True
        self._running = Container(self.name, self.run_id)
        self._running.start(image, options=["--network=none"])
        said = self._running.expect(1, START_LIMIT, "satip-client")
        if said != "ready":
            raise trouble(f"satip-client did not start: {said}")
        self._commit = self.read(f"{INSIDE}/commit").decode().strip()

    def health(self):
        return [] if self._running.alive else ["the container stopped"]

    def versions(self):
        return {COMMIT: self._commit}  # `commit` is that of enigma2, and there is none here

    # A container is used once, so there is no state to keep.

    def snapshot(self):
        return None

    def restore(self, before):
        pass

    def compare(self, before):
        return []

    def logs(self):
        return {
            name: self.read(f"/tmp/{name}.log").decode(errors="replace")
            for name in ("satip-client", "driver")
        }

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

    def _ask(self, question, timeout):
        command = ["python3", f"{INSIDE}/driver.py", "ask"]
        done = self._execute(command, timeout, input=json.dumps(question).encode())
        if done.returncode:
            raise trouble(f"cannot ask the driver: {done.stderr.decode(errors='replace')[-500:]}")
        answer = json.loads(done.stdout)
        if "error" in answer:
            raise RuntimeError(answer["error"])
        return answer

    def tune(self, frequency=11494, *, asks_settings=True, seconds=10, pids=(0, 256)):
        """Tune as the driver of a receiver does, and wait for what the client says.

        asks_settings   some drivers first ask how long tuning may take, others do not

        The answer has `end` (lock, timed out, no answer yet), `after` (seconds) and
        `received` (bytes of the stream until then).
        """
        question = {
            "frequency": frequency,
            "asks_settings": asks_settings,
            "seconds": seconds,
            "pids": list(pids),
        }
        return self._ask(question, seconds + 30)

    def listen(self, seconds=1):
        """Return how many bytes of the stream reach the tuner in this time."""
        return self._ask({"listen": seconds}, seconds + 30)["received"]
