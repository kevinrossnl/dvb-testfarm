# SPDX-License-Identifier: GPL-2.0-or-later
"""The main process of a service. It starts the service and lets it go away and come back.

Usage: run.py NAME

It reads commands from standard input, one per line, and answers each with a
line: `done` or `failed: why`.

    down    end every process of the service; connections are closed
    up      start it again
    freeze  stop every process of the service, without ending it: nothing answers
    thaw    let them go on
    check   fail if the service ended by itself

When the input is closed it ends, and the container with it. That happens when
the test is over, and also when the run of pytest is killed.
"""

import contextlib
import importlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOG = Path("/tmp/service.log")
LIMIT = 30


def processes():
    """Return {process: (parent, state)} for everything in this container."""
    found = {}
    for folder in Path("/proc").glob("[0-9]*"):
        with contextlib.suppress(OSError):
            # The name is between brackets and can hold spaces and brackets itself.
            state, parent = (folder / "stat").read_text().rpartition(")")[2].split()[:2]
            found[int(folder.name)] = int(parent), state
    return found


def of_service():
    """Return the processes of the service, as {process: state}.

    A server may leave our group and become a child of process 1. What came in
    through `docker exec` has a parent outside the container, and is left alone.
    """
    found = processes()
    mine = {}
    for process, (_, state) in found.items():
        top = process
        while top in found and top not in (1, os.getpid()):
            top = found[top][0]
        if process not in (1, os.getpid()) and top != 0 and state != "Z":
            mine[process] = state
    return mine


def wait(condition, what):
    end = time.monotonic() + LIMIT
    while not condition():
        if time.monotonic() > end:
            raise RuntimeError(f"waited {LIMIT} s for {what}")
        time.sleep(0.02)


def answers(port):
    with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), 1):
        return True
    return False


class Service:
    def __init__(self, name, options):
        self.module = importlib.import_module(name)
        self.command = self.module.prepare(options, HERE / "files")
        self.child = None

    def up(self):
        if answers(self.module.PORT):
            raise RuntimeError(f"port {self.module.PORT} is in use already")
        with LOG.open("ab") as log:
            self.child = subprocess.Popen(
                self.command, stdin=subprocess.DEVNULL, stdout=log, stderr=log
            )
        wait(lambda: self.ended() or answers(self.module.PORT), "the service to start")
        self.check()
        if hasattr(self.module, "fill"):
            self.module.fill(HERE / "files")

    def ended(self):
        return self.child.poll() is not None

    def check(self):
        if self.ended():
            lines = LOG.read_text(errors="replace").strip().splitlines()[-8:]
            code = self.child.returncode
            raise RuntimeError(f"the service ended with code {code}: " + " | ".join(lines))

    def signal_all(self, number, done, what):
        """Send a signal until every process has the state we want; new ones may appear."""

        def finished():
            left = [process for process, state in of_service().items() if not done(state)]
            for process in left:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(process, number)
            return not left

        wait(finished, what)

    def down(self):
        self.signal_all(signal.SIGKILL, lambda state: False, "the service to end")
        self.child.wait()

    def freeze(self):
        self.check()
        self.signal_all(signal.SIGSTOP, lambda state: state in "Tt", "the service to stand still")

    def thaw(self):
        self.signal_all(signal.SIGCONT, lambda state: state not in "Tt", "the service to go on")


def answer(action):
    try:
        action()
        print("done", flush=True)
    except Exception as error:
        print("failed:", " ".join(str(error).split()) or type(error).__name__, flush=True)


def main(name):
    options = json.loads((HERE / "options.json").read_text())
    service = Service(name, options)
    actions = {name: getattr(service, name) for name in ("up", "down", "freeze", "thaw", "check")}
    for line in sys.stdin:
        answer(actions[line.strip()])


if __name__ == "__main__":
    if str(HERE) != "/opt/dvb-testfarm" or not Path("/.dockerenv").exists():
        # `down` ends every process it can see that is not its own.
        sys.exit("run.py belongs in a container")
    main(sys.argv[1])
