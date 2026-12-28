# SPDX-License-Identifier: GPL-2.0-or-later
"""Set the clock of a device during a test, and put it back. docs/recording.md explains it.

    pytest_plugins = ["dvb_testfarm.clock"]

Then a test can use the fixture `clock`, with the need `settable-clock`. On the pc that
is a clock in the container; that of the computer never changes.

A wrong clock must not stay behind on somebody's receiver. So before the first change a
small program is started on the device itself. It watches the time since the start of the
device, which nobody can set, and puts the clock back when the test is too late with
that: when the connection is gone, or when the computer with the test is.
"""

import shlex
from datetime import UTC, datetime, timedelta

import pytest

from . import allowed
from .outcome import NoResult, Reason
from .report import evidence

ACTION = "clock"  # for `forbidden` in devices.yaml
NOTE = "/tmp/dvb-testfarm.clock"  # the clock and the time since the start, before the test
MARGIN = 3  # seconds; the clock is read and set in whole seconds
MINUTES = 15

READ = """\
read -r up rest </proc/uptime
echo "$(date +%s) ${up%%.*}"
"""

# The front panel has a clock of its own, from which enigma2 can take the time again. enigma2
# may have written the wrong time to it. A difference of some seconds is normal there.
PUT_BACK = """\
put_back() {
  read -r wall start <"$note"
  read -r up rest </proc/uptime
  now=$((wall + ${up%%.*} - start))
  date -s "@$now" >/dev/null || return 1
  panel=/proc/stb/fp/rtc
  if [ -w $panel ] && read -r found <$panel; then
    off=$((found - now))
    if [ "$off" -gt 60 ] || [ "$off" -lt -60 ]; then echo "$now" >$panel; fi
  fi
  rm -f "$note"
}
"""

GUARD = f"""\
note=$1
mine=$(cat "$note" 2>/dev/null)
[ -n "$mine" ] || exit 0  # the clock was refused, and the note is gone again
{PUT_BACK}
while [ "$(cat "$note" 2>/dev/null)" = "$mine" ]; do
  read -r up rest </proc/uptime
  if [ "${{up%%.*}}" -ge "$2" ]; then put_back; fi
  sleep 1
done
"""

# The environment of the guard is empty: what belongs to a round is stopped by the
# variables in it, and the guard is there for when that round is lost.
SET = f"""\
note={NOTE}
if [ ! -e $note ]; then
  [ -n "$2" ] || exit 4
  read -r up rest </proc/uptime
  echo "$(date +%s) ${{up%%.*}}" >$note || exit 1
  env -i PATH="$PATH" sh -c {shlex.quote(GUARD)} guard $note $((${{up%%.*}} + $2)) \\
    </dev/null >/dev/null 2>&1 &
fi
date -s "@$1" >/dev/null || {{ rm -f $note; exit 3; }}
"""

RESTORE = f"""\
note={NOTE}
{PUT_BACK}
[ -e $note ] || exit 4
put_back
"""

TIMERS = "grep -c '<timer ' /etc/enigma2/timers.xml 2>/dev/null"


class ClockRefused(Exception):
    """The clock stays as it is; the message says why."""


class Clock:
    """The clock of a device. After the `with` it is right again.

    minutes   after so long the device puts the clock back by itself
    allowed   raises an error if this device or this test forbids it
    """

    def __init__(self, dut, minutes=MINUTES, allowed=None):
        self._allowed = allowed or (lambda: dut.check_allowed(ACTION))
        self._dut, self._seconds = dut, int(minutes * 60)
        self._before = None  # the clock and the time since the start
        self._changed = False

    def _script(self, script, *words):
        return self._dut.run(["sh", "-c", script, "sh", *map(str, words)])

    def _read(self):
        found = self._script(READ)
        try:
            clock, start = map(int, found.stdout.split())
        except ValueError:
            raise NoResult(Reason.ERROR, f"the clock cannot be read: {found.stderr}") from None
        return clock, start

    def __enter__(self):
        if self._script(f"[ -e {NOTE} ]").code == 0:  # of a test that was cut off
            self._script(RESTORE)
        self._before = self._read()
        return self

    def now(self):
        """Return the time on the device."""
        return datetime.fromtimestamp(self._read()[0], UTC)

    def set(self, moment):
        """Set the clock. `moment` is a datetime with a time zone."""
        if moment.tzinfo is None:
            raise ValueError("a moment without a time zone can be read in two ways")
        self._allowed()
        if self._dut.receiver and self._script(TIMERS).stdout.strip() not in ("", "0"):
            raise ClockRefused("there are timers on this receiver, and they would start or be lost")
        evidence.step(f"set the clock to {moment.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC")
        # Without `seconds` the note must be there already: the guard starts only once.
        before, self._changed = self._changed, True  # first: the answer can get lost
        seconds = "" if before else self._seconds
        done = self._script(SET, int(moment.timestamp()), seconds)
        if done.code == 4:
            raise self._too_late()
        if done.code:
            self._changed = before
            raise NoResult(Reason.ERROR, f"the clock cannot be set: {done.stderr.strip()}")

    def move(self, **difference):
        """Move the clock: `move(hours=1)`, `move(minutes=-5)`. The words are of timedelta."""
        self.set(self.now() + timedelta(**difference))

    def _too_late(self):
        return NoResult(
            Reason.ERROR,
            f"the test took more than {self._seconds / 60:g} minutes, so the device has put its"
            " clock back; give `minutes`",
            repeat=False,
        )

    def off(self):
        """Return how many seconds the clock is off, compared with before the test."""
        clock, start = self._read()
        return clock - self._before[0] - (start - self._before[1])

    def __exit__(self, kind, *error):
        if not self._changed:
            return
        done = self._script(RESTORE)
        if abs(off := self.off()) > MARGIN:
            raise NoResult(Reason.NOT_RESTORED, f"the clock is off by {off} s after the test")
        if done.code == 4 and kind is None:
            raise self._too_late()
        self._changed = False


@pytest.fixture
def clock(request, dut):
    """The clock of the device under test. It is put back after the test."""
    if not dut.offered.get("settable-clock"):
        pytest.skip(f"{dut.device.name} does not offer settable-clock")
    with Clock(dut, allowed=allowed.check(request, dut, ACTION)) as clock:
        yield clock
