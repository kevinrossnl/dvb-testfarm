# SPDX-License-Identifier: GPL-2.0-or-later
"""CEC for enigma2 on the pc, without hardware: the test plays the tv.

Use it as the Observer of the module `cec`:

    @pytest.fixture
    def cec_observer(dut):
        return PcObserver(dut)

Only the driver is imitated. What enigma2 does with a message, and what it says,
is the work of its own C++ and Python.
"""

import json
from pathlib import Path

from ..outcome import NoResult, Reason
from .cec import Observer

INSIDE = Path(__file__).with_name("cec_pc_inside.py")
PROGRAM = "/tmp/cec_pc_inside.py"
LINE = "/tmp/cec-line"


class PcObserver(Observer):
    """`dut` is a place of the kind `pc`. enigma2 starts again when this opens."""

    def __init__(self, dut):
        self.dut = dut
        self._read = 0  # how many bytes of the line were read before

    def _ask(self, *words):
        answer = self.dut.run(["python3", PROGRAM, *words], timeout=60)
        if answer.code:
            raise NoResult(Reason.ERROR, f"the imitated CEC driver: {answer.stderr.strip()}")

    def open(self):
        self.dut.write(PROGRAM, INSIDE.read_bytes())
        self._ask("start")

    def receive(self):
        new = self.dut.read(LINE)[self._read :]
        new = new[: new.rfind(b"\n") + 1]  # the last line may not be complete yet
        self._read += len(new)
        return [
            (moment, bytes.fromhex(frame)) for moment, frame in map(json.loads, new.splitlines())
        ]

    def transmit(self, frame):
        self._ask("send", frame.hex())
