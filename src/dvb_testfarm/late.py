# SPDX-License-Identifier: GPL-2.0-or-later
"""A program that enigma2 waits for, under control of the test. docs/endurance.md explains it.

enigma2 starts programs for slow work: search for Wi-Fi, mount a disk, install a
package. The answer comes later, and by then the user may have closed the screen.
Here the test decides when the answer comes.
"""

import shlex
import uuid

from .wait import wait_until

LIMIT = 10
LONGEST = 600  # seconds; a program that nobody lets answer does not stay forever

# Every start gets a number. `mkdir` fails if another one has it, so two at once
# get different numbers. The file `pid` appears in one step, with its content.
SCRIPT = """\
#!/bin/sh
number=1
until mkdir {folder}/$number 2>/dev/null; do
  number=$((number + 1))
  [ $number -le 999 ] || exit 1
done
here={folder}/$number
printf '%s\\n' "$*" >$here/words
echo $$ >$here/new && mv $here/new $here/pid
end=$(($(date +%s) + {longest}))
until [ -e $here/code ]; do
  [ $(date +%s) -lt $end ] || exit 1
  sleep 0.1 2>/dev/null || sleep 1
done
cat $here/answer
exit $(cat $here/code)
"""

# A program that has ended but that enigma2 has not noticed yet is a zombie (Z).
STATE = """\
pid=$(cat {here}/pid) || exit 1
[ -r /proc/$pid/stat ] || {{ echo gone; exit 0; }}
sed 's/.*) //; s/ .*//' /proc/$pid/stat 2>/dev/null || echo gone
"""


class SlowProgram:
    """Takes the place of one program on the device, until the end of the test.

    `files` is the fixture of that name; it puts the real program back.
    """

    def __init__(self, dut, files, path):
        self.dut = dut
        self.path = path
        self.folder = f"/tmp/dvb-testfarm-late-{uuid.uuid4().hex}"
        self._seen = 0
        script = SCRIPT.format(folder=self.folder, longest=LONGEST)
        files.put(path, script.encode())
        self._run(f"mkdir {self.folder} && chmod 755 {shlex.quote(path)}")

    def _run(self, script):
        done = self.dut.run(["sh", "-c", script])
        if done.code:
            raise OSError(done.stderr.strip() or f"exit code {done.code}")
        return done.stdout

    def wait_for_start(self, timeout=LIMIT):
        """Wait until enigma2 has started the program once more, and return that start."""
        number = self._seen + 1
        here = f"{self.folder}/{number}"
        wait_until(
            lambda: self._run(f"[ ! -e {here}/pid ] || echo yes").strip(),
            timeout,
            f"enigma2 to start {self.path}, for the {number}. time",
            interval=0.1,
        )
        self._seen = number
        return Started(self, here, self._run(f"cat {here}/words").rstrip("\n"))


class Started:
    """One time that the program runs. It waits until the test lets it answer."""

    def __init__(self, program, here, words):
        self._program = program
        self._here = here
        self.words = words  # what came after the name of the program

    def is_running(self):
        """Tell whether it still waits. Closing a screen may have stopped it."""
        state = self._program._run(STATE.format(here=self._here)).strip()
        return state not in ("gone", "Z", "X")

    def answer(self, text="", code=0, timeout=LIMIT):
        """Let it print this text and end. Return when enigma2 has noticed the end."""
        if not self.is_running():
            raise RuntimeError(f"{self._program.path} was stopped already, so it cannot answer")
        self._program.dut.write(f"{self._here}/answer", text.encode())
        self._program._run(
            f"echo {int(code)} >{self._here}/new && mv {self._here}/new {self._here}/code"
        )
        # enigma2 calls back in the same step in which it takes the exit code.
        wait_until(
            lambda: self._program._run(STATE.format(here=self._here)).strip() == "gone",
            timeout,
            f"enigma2 to notice that {self._program.path} has ended",
            interval=0.1,
        )
