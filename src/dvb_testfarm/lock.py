# SPDX-License-Identifier: GPL-2.0-or-later
"""The lock on a receiver: one test at a time, whoever starts it.

The lock is a small file on the receiver itself, so that every computer sees
it. It says who holds it and until when, and is extended during a long test.

Nobody can trust the clock of a receiver: after a start it may say 1970. So the
file holds two end times. As long as the receiver has not been restarted, the
time since its start decides. After a restart the clocks of the computers do.

A lock is only changed while holding a mutex: a directory in /tmp, which exists
for a moment and does not survive a restart. That makes "look and then replace"
one step, also when two computers find the same expired lock.
"""

import contextlib
import re
import shlex
import threading
import time
import uuid

from .connect.ssh import NoConnection
from .outcome import NoResult, Reason

NAME = "dvb-testfarm.lock"
MUTEX = "/tmp/dvb-testfarm.mutex"
POLL = 5  # seconds between two attempts
MARGIN = 60  # seconds that the clocks of two computers may differ
LONGEST_NAME = 60

VOLATILE = ("tmpfs", "ramfs", "devtmpfs")
NETWORK = ("nfs", "nfs4", "cifs", "smb3", "smbfs", "autofs", "fuse.sshfs", "fuse.curlftpfs")

WHERE = """\
cd {folder} 2>/dev/null || {{ echo missing; exit 0; }}
echo "folder $(pwd -P)"
for file in /boot/STARTUP /boot/STARTUP_*; do
  [ -e "$file" ] && echo multiple
done
grep -q rootsubdir= /proc/cmdline && echo multiple
sed 's/^/mount /' /proc/mounts
"""

# Nothing is printed while the mutex is held: a lost connection would stop the
# script there. After Ctrl-C the script is stopped with a signal. It then does not
# end before the mutex is gone, or nobody could lock until the receiver restarts.
CHANGE = """\
lock={lock}
mutex={mutex}
stopped=
trap 'stopped=1' TERM HUP INT PIPE  # PIPE: a shell also tells that a command was stopped
tries=0
until mkdir "$mutex" 2>/dev/null; do
  [ -z "$stopped" ] || exit 1
  tries=$((tries + 1))
  if [ $tries -ge 10 ]; then echo stuck; exit 0; fi
  sleep 1
done
read -r uptime rest </proc/uptime
uptime=${{uptime%%.*}}
read -r boot </proc/sys/kernel/random/boot_id
id= owner= begin= end= old_boot= uptime_end=
state=free
if [ -e "$lock" ]; then
  while IFS='=' read -r name value; do
    case $name in
      id) id=$value ;;
      owner) owner=$value ;;
      begin) begin=$value ;;
      end) end=$value ;;
      boot) old_boot=$value ;;
      uptime_end) uptime_end=$value ;;
    esac
  done <"$lock"
  state=held
  case "$end$uptime_end" in *[!0-9]*) id= ;; esac
  if [ -z "$id" ] || [ -z "$end" ] || [ -z "$uptime_end" ]; then
    state=unreadable
  else
    case " {own} " in *" $id "*) state=own ;; esac
    if [ $state = held ]; then
      if [ "$old_boot" = "$boot" ]; then
        [ "$uptime" -gt "$uptime_end" ] && state=expired
      else
        [ {now} -gt $((end + {margin})) ] && state=expired
      fi
    fi
  fi
fi
[ "$old_boot" = "$boot" ] && [ -n "$uptime_end" ] && end=$(({now} + uptime_end - uptime))
done=
place() {{
  printf '%s\\n' format=1 id={id} owner={owner} begin={begin} end=$(({now} + {lease})) \\
    boot="$boot" uptime_end=$((uptime + {lease})) 2>/dev/null >"$lock.new" &&
    sync && mv -f "$lock.new" "$lock" && done=1
  rm -f "$lock.new"
}}
[ -n "$stopped" ] || {{ {action}; }}
rmdir "$mutex" || rmdir "$mutex"  # the signal may have stopped the first one
echo "state $state"
echo "done $done"
echo "owner $owner"
echo "end $end"
"""

ACQUIRE = "case $state in free|expired|own) place ;; esac"
EXTEND = "[ $state = own ] && place"
RELEASE = '[ $state = own ] && rm -f "$lock" && done=1'


def now():
    return time.time()


def printable(text):
    """Return a name on one line, without anything a terminal acts on."""
    text = "".join(char if char.isprintable() else " " for char in str(text))
    return re.sub(" +", " ", text).strip()[:LONGEST_NAME]


class Keeper:
    """Extends the lock in the background, until it is stopped."""

    def __init__(self, extend, interval):
        self._stop = threading.Event()
        self._extend = extend
        self._interval = interval
        self._thread = threading.Thread(target=self._work, name="dvb-testfarm lock", daemon=True)
        self._thread.start()

    def _work(self):
        while not self._stop.wait(self._interval):
            # Without a connection, try again: the lock is valid for a while.
            with contextlib.suppress(Exception, NoResult):
                self._extend()

    def stop(self):
        self._stop.set()
        self._thread.join()


class Lock:
    def __init__(self, ssh, owner, folder, lease, single_image=False):
        self.ssh = ssh
        self.owner = printable(owner) or "somebody"
        self.folder = folder
        self.lease = lease  # seconds
        self.single_image = single_image
        self.id = uuid.uuid4().hex
        self.held = False
        self.keeper = None
        self._maybe = False  # the receiver may have our lock, but we did not hear it
        self._begin = 0

    @property
    def path(self):
        return f"{self.folder.rstrip('/')}/{NAME}"

    def _refuse(self, why):
        return NoResult(
            Reason.ERROR, f"{self.ssh.name}: no lock possible in {self.folder}: {why}", repeat=False
        )

    def check_place(self):
        """Refuse a place where the lock would not do its work."""
        lines = self.ssh.ask(WHERE.format(folder=shlex.quote(self.folder))).splitlines()
        if "missing" in lines:
            raise self._refuse("that directory does not exist on the receiver")
        folder = next(line[7:] for line in lines if line.startswith("folder "))
        mount, kind = "/", ""
        for line in lines:
            if not line.startswith("mount "):
                continue
            _, _, point, fstype, *_ = line.split(" ")
            inside = folder == point or folder.startswith(point.rstrip("/") + "/")
            if inside and len(point) >= len(mount):  # the last one is on top
                mount, kind = point, fstype
        if kind in VOLATILE:
            raise self._refuse("what is there does not survive a restart")
        if kind in NETWORK:
            raise self._refuse("that is network storage, which other receivers may share")
        if mount == "/" and "multiple" in lines and not self.single_image:
            raise self._refuse(
                "the receiver can start more than one image, and this storage belongs to one of"
                " them; set lock_dir to a directory on a disk that every image mounts, or"
                " single_image: true if you use one image only"
            )

    def _change(self, action, own):
        script = CHANGE.format(
            lock=shlex.quote(self.path),
            mutex=MUTEX,
            own=" ".join(own),
            now=int(now()),
            margin=MARGIN,
            id=self.id,
            owner=shlex.quote(self.owner),
            begin=self._begin,
            lease=max(1, int(self.lease)),
            action=action,
        )
        answer = self.ssh.ask(script)
        if answer.strip() == "stuck":
            raise NoResult(
                Reason.ERROR,
                f"{self.ssh.name}: {MUTEX} stays on the receiver, left by a change of the lock"
                " that was interrupted; restart the receiver or remove that directory",
            )
        found = dict(line.partition(" ")[::2] for line in answer.splitlines())
        found["owner"] = printable(found["owner"])
        return found

    def acquire(self, wait, earlier=()):
        """Take the lock, and wait at most `wait` seconds for it.

        `earlier` holds the ids of rounds of this computer that were cut off.
        Returns a remark when somebody else left an expired lock.
        """
        self.check_place()
        limit = time.monotonic() + wait
        while True:
            self._begin = int(now())
            self._maybe = True
            try:
                found = self._change(ACQUIRE, [self.id, *earlier])
            except NoConnection as error:
                self._maybe = error.started
                raise
            if found["done"]:
                break
            self._maybe = False
            if found["state"] != "held" and found["state"] != "unreadable":
                raise self._refuse("the file cannot be written")
            left = limit - time.monotonic()
            if left <= 0:
                raise self._busy(found)
            time.sleep(min(POLL, left))
        self.held = True
        self.keeper = Keeper(self.extend, self.lease / 3)
        if found["state"] == "expired":
            return f"a round of {found['owner']} was never finished; its lock had expired"
        return None

    def confirm(self):
        """Raise `busy` when somebody else has the receiver now. If not, extend the lock.

        For the moment before a restart or a switch of the power. A lock expires when
        this computer slept or had no network for a while, and then this round goes on
        without knowing it.
        """
        try:
            found = self._change(EXTEND, [self.id])
        except NoConnection:
            raise
        except NoResult:  # the lock cannot be looked at; what we know last is that it is ours
            return
        # `free` is no reason: the image that runs now may not mount the disk with the lock.
        if found["state"] in ("held", "unreadable"):
            raise NoResult(
                Reason.BUSY,
                f"{self.ssh.name}: the lock was lost during the test: {self._holder(found)}",
                repeat=False,
            )

    @staticmethod
    def _holder(found):
        return f"now held by {found['owner']}" if found["owner"] else "it is gone"

    def _busy(self, found):
        if found["state"] == "unreadable":
            detail = f"the lock cannot be read; if nobody uses the receiver, remove {self.path}"
            return NoResult(Reason.BUSY, f"{self.ssh.name}: {detail}")
        until = time.strftime("%H:%M", time.gmtime(int(found["end"])))
        return NoResult(
            Reason.BUSY, f"{self.ssh.name} is used by {found['owner']} until {until} UTC"
        )

    def extend(self):
        self._change(EXTEND, [self.id])

    def release(self):
        """Remove our lock, never that of somebody else. Harmless without a lock."""
        if self.keeper:
            self.keeper.stop()
            self.keeper = None
        if not self._maybe:
            return
        found = self._change(RELEASE, [self.id])
        self._maybe = False
        held, self.held = self.held, False
        if held and found["state"] == "own" and not found["done"]:
            raise RuntimeError(f"the lock cannot be removed; it expires by itself: {self.path}")
        if held and not found["done"]:
            raise RuntimeError(f"the lock was lost during the test: {self._holder(found)}")
