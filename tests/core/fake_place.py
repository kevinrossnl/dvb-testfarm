# SPDX-License-Identifier: GPL-2.0-or-later
"""A place that exists in memory only.

It does what its settings say, and writes every step to a file, so that a test
can see what happened and in which order.
"""

import json
import os
from pathlib import Path

from dvb_testfarm.outcome import NoResult, Reason
from dvb_testfarm.places.base import Place
from dvb_testfarm.secrets import Secret


class FakePlace(Place):
    receiver = False
    settings = {
        "journal": str,
        "script": str,  # JSON: what a step does, by step; a list is used up one by one
        "password": Secret,
    }

    def __init__(self, device):
        super().__init__(device)
        self.script = json.loads(device.settings.get("script", "{}"))
        self.state = "clean"

    def step(self, name, normal=None):
        """Write down the step and do what the script says."""
        with Path(self.device.settings.get("journal", "journal.txt")).open("a") as journal:
            journal.write(f"{self.device.name} {name}\n")
        action = self.script.get(name, normal)
        if isinstance(action, list) and name not in ("health", "remarks"):
            action = action.pop(0) if action else normal
        match action:
            case "busy":
                raise NoResult(Reason.BUSY, "in use by another run until 12:30")
            case "error":
                raise OSError(f"no route during {name}")
            case "interrupt":
                raise KeyboardInterrupt
            case "tell":
                self.say(f"{name} takes long")
            case "vanish":
                os._exit(9)  # like a crash: what was not written yet is lost
            case "no result":
                raise NoResult(Reason.CONNECTION, f"lost during {name}")
            case "leak":
                raise OSError(f"login with {self.device.settings['password'].reveal()} refused")
        return action

    def properties(self):
        return self.script.get("properties", {})

    def has(self, need):
        # Such a place can build any commit, but has to know which one.
        return need.name == "enigma2.commit" or super().has(need)

    def prepare(self, needs, test):
        self.step("prepare")
        for need in needs.must:
            if need.name == "enigma2.commit":
                self.script["versions"] = {"commit": need.value}

    def health(self):
        problems = self.step("health", [])
        return problems.pop(0) if problems and isinstance(problems[0], list) else problems

    def recover(self):
        self.step("recover")

    def versions(self):
        return self.step("versions", {"commit": "0123abc", "image": "example 1.0"})

    def snapshot(self):
        self.step("snapshot")
        return self.state

    def logs(self):
        return self.step("logs", {"enigma2": "a line in the device log"})

    def remarks(self):
        return self.step("remarks") if "remarks" in self.script else []

    def restore(self, before):
        self.step("restore")
        self.state = before

    def compare(self, before):
        return self.step("compare", [] if self.state == before else ["state"])

    def release(self):
        self.step("release")

    def close(self):
        self.step("close")

    # For the tests that use it as `dut`.

    def mute(self):
        self.check_allowed("mute")
        self.step("mute")

    def change(self):
        self.step("change")
        self.state = "changed"

    def lose_connection(self):
        self.step("lose_connection")
        raise NoResult(Reason.CONNECTION, "the device stopped answering")

    def flaky(self):
        if self.step("flaky") == "lost":
            raise NoResult(Reason.CONNECTION, "the device stopped answering")


class FakeReceiver(FakePlace):
    receiver = True
