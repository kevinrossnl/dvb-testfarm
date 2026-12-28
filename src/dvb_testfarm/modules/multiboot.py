# SPDX-License-Identifier: GPL-2.0-or-later
"""Disruptive tests in another image of the same receiver. docs/multiboot.md explains it.

A receiver with more than one image has a file for every slot, STARTUP_1 and so on,
and STARTUP, which says what starts by default. Nothing here ever writes STARTUP. A
test image starts from STARTUP_ONCE, a file that the receiver removes while it starts.
So whatever happens after that, the next start is the default image again.

What is going on is written down on the disk that all images share, next to the lock.
When this computer disappears, the next round finishes it, from any computer.
"""

import base64
import contextlib
import dataclasses
import datetime
import hashlib
import hmac
import json
import shlex
import subprocess
import time
from types import SimpleNamespace

from .. import health, logs
from ..backup import private_folder
from ..connect.ssh import NoConnection, Ssh
from ..lock import Lock
from ..needs import Impact
from ..outcome import NoResult, Reason
from ..places.receiver import ReceiverPlace
from . import flash, power

ACTION = "reboot"  # for `forbidden` in devices.yaml
SLOT, IMAGE = "multiboot.slot", "multiboot.image"
ONCE = "STARTUP_ONCE"
NOTE = "dvb-testfarm.start"  # next to the lock
PAUSE = 5  # seconds between two questions while the receiver starts
START_MINUTES = 6
SETTLE_LIMIT = 180  # seconds for the program to get to rest after a start
RECOVERY_LOG = 200_000  # bytes of one log, when nobody knows what is new in it

LOOK = """\
echo "boot $(cat /proc/sys/kernel/random/boot_id)"
echo "cmdline $(cat /proc/cmdline)"
for file in /boot/STARTUP /boot/STARTUP_*; do
  [ -f "$file" ] && [ "$(wc -c <"$file")" -le 4096 ] || continue
  sum=$(md5sum <"$file" | cut -c 1-32)
  echo "startup ${file##*/} $sum $(tr -s '\\r\\n' '  ' <"$file")"
done
# The program that removes the file is in the first part of the start itself.
if [ -f /boot/STARTUP.cpio.gz ] && gzip -dc /boot/STARTUP.cpio.gz | grep -q STARTUP_ONCE; then
  echo "once yes"
fi
sed 's/^/mount /' /proc/mounts
[ ! -f @NOTE@ ] || sed 's/^/note /' @NOTE@
"""

# What is in a slot, read from its folder. Of a host key only the public part comes over.
INSPECT = """\
cd @FOLDER@ 2>/dev/null || { echo missing; exit 0; }
for file in usr/lib/enigma.info etc/image-version; do
  [ -f "$file" ] && sed -n "s/^\\([a-z_]*\\) *= *'*\\([^']*\\)'*$/info \\1 \\2/p" "$file"
done
for file in etc/dropbear/*host_key; do
  [ -f "$file" ] || continue
  dropbearkey -y -f "$file" 2>/dev/null | sed -n 's/^\\([^ ]* AAAA[^ ]*\\).*/key \\1/p'
done
for file in etc/ssh/ssh_host_*_key.pub; do
  [ -f "$file" ] && sed -n 's/^\\([^ ]* [^ ]*\\).*/key \\1/p' "$file"
done
for file in etc/dropbear/authorized_keys home/root/.ssh/authorized_keys; do
  [ -f "$file" ] && grep -qF -- @LOGIN@ "$file" && echo "login yes" && break
done
[ -r @KERNEL@ ] && echo "kernel $(md5sum <@KERNEL@ | cut -c 1-32)"
true
"""

# First the note and then the start, each complete and on the disk before the next.
PREPARE = """\
set -e
trap 'rm -f /boot/STARTUP_ONCE.new' EXIT
[ ! -e /boot/STARTUP_ONCE ]
printf '%s\\n' @LINES@ >@NOTE@.new
sync
mv -f @NOTE@.new @NOTE@
sync
cp /boot/@FILE@ /boot/STARTUP_ONCE.new
cmp -s /boot/@FILE@ /boot/STARTUP_ONCE.new
sync
mv -f /boot/STARTUP_ONCE.new /boot/STARTUP_ONCE
sync
"""

RUNNING = """\
running() {
  for file in /proc/[0-9]*/comm; do
    read -r name <"$file" && [ "$name" = @PROGRAM@ ] && return 0
  done 2>/dev/null
  return 1
}
"""

# The program gets the time to save its settings. The restart itself comes after the answer.
RESTART = (
    RUNNING
    + """\
if running; then
  @STOP@
  tries=0
  while running && [ $tries -lt 60 ]; do tries=$((tries + 1)); sleep 1; done
fi
sync
(trap '' HUP; sleep 1; reboot) </dev/null >/dev/null 2>&1 &
"""
)

# After a restart that did not go on, such as after Ctrl-C, the program can be stopped. A
# restart that still comes, with runlevel 6, is left alone.
WAKE = (
    RUNNING
    + """\
running && exit 0
sleep 5
case $(runlevel 2>/dev/null) in *[06]) exit 0 ;; esac
if ! running; then
  @START@
fi
"""
)


# In front of every script of a test, so that none of it ever runs in the default image.
GUARD = """\
read -r now </proc/sys/kernel/random/boot_id
[ "$now" = @BOOT@ ] || { echo @MARK@ >&2; exit 98; }
"""
OTHER_START = "dvb-testfarm: this is another start"


def fill(script, **values):
    for name, value in values.items():
        script = script.replace(f"@{name}@", value)
    return script


@dataclasses.dataclass(frozen=True)
class Seen:
    """What the receiver says about its slots."""

    boot: str  # the id of this start
    running: tuple  # (root, folder)
    startup: dict  # {name of the file: text}
    sums: dict  # {name of the file: md5}
    once: bool  # whether it is known that it removes STARTUP_ONCE
    mounts: tuple  # (device, folder)
    note: dict  # what a round wrote down that is not finished

    @property
    def default(self):
        return flash.target(self.startup.get(flash.STARTUP, ""))[0]

    @property
    def at_home(self):
        return self.running == self.default

    @property
    def slots(self):
        """Return the file to start every slot with: {slot: name}."""
        found = {}
        for name in sorted(self.startup):
            if (slot := flash.slot_of_file(name)) is not None:
                found.setdefault(slot, name)
        return found

    def place(self, slot):
        """Return the folder of a slot and its kernel, as far as they can be read now."""
        (root, folder), kernel = flash.target(self.startup[self.slots[slot]])
        for device, where in self.mounts:
            if device == root and where != "/":
                inside = None if kernel is None else f"{where}/{kernel.lstrip('/')}"
                if kernel and kernel.startswith("/dev/"):
                    inside = kernel
                return (f"{where}/{folder}" if folder else where), inside
        return None, None


def look(ssh, note):
    lines = [line.partition(" ")[::2] for line in ssh.ask(fill(LOOK, NOTE=note)).splitlines()]
    values, startup, sums, mounts, notes = {}, {}, {}, [], {}
    for kind, rest in lines:
        if kind == "startup":
            name, digest, *text = rest.split(" ", 2)
            startup[name], sums[name] = "".join(text).strip(), digest
        elif kind == "mount":
            device, folder = rest.split(" ")[:2]
            mounts.append((device, folder))
        elif kind == "note":
            name, _, value = rest.partition("=")
            notes[name] = value
        else:
            values[kind] = rest
    running = flash.target(values["cmdline"])[0]
    once = values.get("once") == "yes"
    return Seen(values["boot"], running, startup, sums, once, tuple(mounts), notes)


@dataclasses.dataclass(frozen=True)
class Slot:
    """What is on the disk in one slot, read there and not remembered."""

    info: dict
    keys: frozenset  # the public host keys, as (type, key)
    login: bool  # whether our login key is in it
    kernel: str | None  # md5

    @property
    def image(self):
        return self.info.get("distro") or "unknown"

    @property
    def text(self):
        names = ("distro", "imageversion", "imagebuild")
        return " ".join(filter(None, map(self.info.get, names))) or "an unknown image"


def inspect(ssh, folder, kernel, login):
    """Return what is in a folder with an image; None without one."""
    script = fill(
        INSPECT,
        FOLDER=shlex.quote(folder),
        KERNEL=shlex.quote(kernel or "/nothing"),
        LOGIN=shlex.quote(login),
    )
    info, keys, values = {}, set(), {}
    for line in ssh.ask(script, timeout=60).splitlines():
        kind, _, rest = line.partition(" ")
        if kind == "missing":
            return None
        if kind == "info":
            name, _, value = rest.partition(" ")
            info.setdefault(name, value.strip())
        elif kind == "key":
            keys.add(tuple(rest.split(" ")))
        else:
            values[kind] = rest
    return Slot(info, frozenset(keys), values.get("login") == "yes", values.get("kernel"))


def known_keys(path, address, port=22):
    """Return the host keys that the user trusts for this address, as (type, key)."""
    name = address if port == 22 else f"[{address}]:{port}"
    found = set()
    for line in path.read_text().splitlines():
        words = line.split()
        if len(words) < 3 or words[0].startswith(("#", "@")):
            continue
        if words[0].startswith("|1|"):
            _, _, salt, wanted = words[0].split("|")
            made = hmac.new(base64.b64decode(salt), name.encode(), hashlib.sha1).digest()
            fits = hmac.compare_digest(base64.b64encode(made).decode(), wanted)
        else:
            fits = name in words[0].split(",")
        if fits:
            found.add((words[1], words[2]))
    return found


def public_key(path):
    """Return the public part of a login key, without the comment."""
    beside = path.with_name(path.name + ".pub")
    if beside.is_file():
        text = beside.read_text()
    else:
        command = ["ssh-keygen", "-y", "-P", "", "-f", str(path)]
        try:
            text = subprocess.run(
                command, capture_output=True, text=True, check=True, timeout=10
            ).stdout
        except (OSError, subprocess.SubprocessError):
            raise NoResult(
                Reason.ERROR, "the public part of settings.key_file cannot be read", repeat=False
            ) from None
    words = text.split()
    if len(words) < 2:
        raise NoResult(Reason.ERROR, "settings.key_file has no public part", repeat=False)
    return words[1]


def reasons_not_to_start(seen, number, slot, trusted, started, allow_new):
    """Return every reason not to start this slot, as a list. Empty means: allowed.

    slot      what is in it, from `inspect`; None when that is not known
    trusted   the host keys in known_hosts
    started   the kernels that started before on this receiver, as md5
    """
    try:
        flash.slot_number(number)
    except flash.FlashRefused as error:
        return [str(error)]
    asked = SimpleNamespace(startup=seen.startup, running=seen.running)
    reasons = list(flash._slot_reasons(asked, number))
    if not seen.at_home:
        reasons.append("the receiver does not run its default image now")
    if not seen.once:
        reasons.append(f"it is not known whether this receiver removes {ONCE} when it starts")
    if ONCE in seen.startup:
        reasons.append(f"there is a {ONCE} already, and it is not ours")
    if slot is None:
        reasons.append(f"what is in slot {number} cannot be read")
        return reasons
    if not slot.info:
        reasons.append(f"there is no image in slot {number}")
    if not slot.keys:
        reasons.append(f"the image in slot {number} has no host key yet; start it by hand first")
    elif not slot.keys & trusted:
        reasons.append(
            f"the host key of the image in slot {number} is not in known_hosts,"
            " so nobody could log in to bring the receiver back"
        )
    if not slot.login:
        reasons.append(f"the image in slot {number} does not accept the login key")
    if slot.kernel not in started and not allow_new:
        reasons.append(
            f"the kernel of slot {number} never started here. If it hangs before it removes"
            f" {ONCE}, the receiver starts it again and again, and only a person at the"
            " receiver can stop that; allow it with settings.allow_new_kernel"
        )
    return reasons


class GuardedSsh(Ssh):
    """A connection that can be tied to one start of the receiver.

    When the power fails during a test, the receiver comes back with its default image.
    What the test still wants to do was meant for the test image.
    """

    only = None  # the id of the start that may be used; None: any

    def _wrap(self, script, token):
        if self.only is not None:
            guard = fill(GUARD, BOOT=shlex.quote(self.only), MARK=shlex.quote(OTHER_START))
            script = guard + script
        return super()._wrap(script, token)

    def call(self, script, timeout=30):
        answer = super().call(script, timeout)
        if self.only is not None and answer.code == 98 and OTHER_START.encode() in answer.stderr:
            raise NoResult(
                Reason.CONNECTION,
                f"{self.name}: the receiver started again during the test, and that was not us",
                repeat=False,
            )
        return answer

    def put(self, *arguments, **more):
        self.call("true")
        return super().put(*arguments, **more)


class HomeLock(Lock):
    """The lock of a receiver, that first brings the receiver back to its default image.

    An earlier round may have been cut off in a test image. What the core does after the
    lock, such as a backup and a comparison, is about the default image.
    """

    def __init__(self, *arguments, first):
        super().__init__(*arguments)
        self._first = first

    def acquire(self, wait, earlier=()):
        remarks = [super().acquire(wait, earlier), self._first()]
        return "; ".join(filter(None, remarks)) or None


class MultibootReceiver(ReceiverPlace):
    """A receiver whose disruptive tests run in a test image. Other tests are as ever."""

    settings = {
        **ReceiverPlace.settings,
        **power.SETTINGS,
        "test_slots": list,
        "start_minutes": int,
        "allow_new_kernel": bool,
    }

    def __init__(self, device):
        super().__init__(device)
        self._away = False  # whether the receiver may be in a test image
        self._home = None  # its state before that
        self._saved = False  # whether the logs of this start are safe
        self._wanted = None  # md5 of STARTUP before the start
        self.slot = None  # the slot that a test runs in

    @property
    def ssh(self):
        if self._ssh is None:
            plain = super().ssh
            self._ssh = GuardedSsh(
                plain.name,
                plain.address,
                plain.key_file,
                plain.known_hosts,
                user=plain.user,
                port=plain.port,
            )
        return self._ssh

    @property
    def missing(self):
        """The secrets without a value. Without its plug the receiver still works."""
        return [name for name in self._missing if name != "settings.power_token"]

    @missing.setter
    def missing(self, names):
        self._missing = names

    # Choosing

    def properties(self):
        return {**super().properties(), "multiboot": bool(self.device.settings.get("test_slots"))}

    def has(self, need):
        slots = self.device.settings.get("test_slots", ())
        if need.name == SLOT and need.sign == "=":
            return need.value in map(str, slots)
        if need.name == IMAGE and need.sign == "=":
            return bool(slots)  # what is in them, only the receiver knows
        return super().has(need)

    # Before the test

    def _new_lock(self):
        plain = super()._new_lock()
        return HomeLock(
            plain.ssh,
            plain.owner,
            plain.folder,
            plain.lease,
            self.device.settings.get("single_image", False),
            first=self._finish_start,
        )

    @property
    def _note(self):
        folder = self.device.settings.get("lock_dir", "/etc").rstrip("/")
        return shlex.quote(f"{folder}/{NOTE}")

    def _look(self):
        return look(self.ssh, self._note)

    def prepare(self, needs, test):
        self.slot = self._home = None
        self._saved, self.ssh.only = False, None
        if needs.impact != Impact.DISRUPTIVE:
            super().prepare(needs, test)
            return
        self.check_allowed(ACTION)
        if self.device.role != "free":
            raise self.wrong("this test is disruptive", "the receiver has no `role: free`")
        if self.device.settings.get("single_image"):
            raise self.wrong("settings.single_image", "the lock must be seen from every image")
        super().prepare(dataclasses.replace(needs, impact=Impact.SAFE), test)
        # From here on it is about the default image. A recording makes this `busy`.
        if problems := super().health():
            raise NoResult(Reason.UNHEALTHY, f"{self.device.name}: {'; '.join(problems)}")
        self._home = super().snapshot()
        self._storage = None  # a test image has files of its own, and they are nobody's
        self._may_change = True
        number, slot, seen = self._choose(needs)
        try:
            self._start(number, slot, seen)
        except BaseException as error:
            if self._away:
                self._try_to_go_home(error)
            raise

    def _choose(self, needs):
        """Return the first slot that fits, what is in it, and what the receiver says."""
        wanted = {need.name: need.value for need in needs.must if need.sign == "="}
        seen = self._look()
        trusted = known_keys(self.ssh.known_hosts, self.ssh.address, self.ssh.port)
        login = public_key(self.ssh.key_file)
        refused = []
        for number in self.device.settings.get("test_slots", ()):
            if wanted.get(SLOT, str(number)) != str(number):
                continue
            slot = None
            if number in seen.slots:
                folder, kernel = seen.place(number)
                slot = folder and inspect(self.ssh, folder, kernel, login)
            if IMAGE in wanted and slot and slot.image.lower() != wanted[IMAGE].lower():
                refused.append(f"slot {number} has {slot.text}")
                continue
            reasons = reasons_not_to_start(
                seen,
                number,
                slot,
                trusted,
                self._started_kernels(),
                self.device.settings.get("allow_new_kernel", False),
            )
            if not reasons:
                return number, slot, seen
            refused += reasons
        raise self.wrong("no test image can be started", "; ".join(refused) or "no slot fits")

    # The kernels that are known to start

    @property
    def _kernels(self):
        return self.work_dir / "started-kernels.json"

    def _started_kernels(self):
        try:
            return json.loads(self._kernels.read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def _remember_kernel(self, digest):
        if digest is not None:
            known = {**self._started_kernels(), digest: f"{datetime.date.today()}"}
            private_folder(self.work_dir)
            self._kernels.write_text(json.dumps(known))

    # There

    def _start(self, number, slot, seen):
        """Start the image in a slot, once."""
        asleep = self._asleep()
        self._check_quiet()
        lines = {
            "round": self._round.id,
            "slot": number,
            "startup": seen.sums[flash.STARTUP],
            "asleep": "yes" if asleep else "no",
        }
        self.say(f"starting {slot.text} from slot {number}")
        self._wanted = seen.sums[flash.STARTUP]
        self._away = True  # from the first byte, also when the answer does not come through
        done = self.ssh.call(
            fill(
                PREPARE,
                LINES=" ".join(shlex.quote(f"{name}={value}") for name, value in lines.items()),
                NOTE=self._note,
                FILE=seen.slots[number],
            )
        )
        if done.code:
            raise self.wrong(ONCE, "it cannot be written")
        now = self._look()
        if now.sums != {**seen.sums, ONCE: seen.sums[seen.slots[number]]}:
            raise self.wrong(ONCE, "the files that choose an image are not as they should be")
        there = self._restart(now)
        if there.running != flash.target(seen.startup[seen.slots[number]])[0]:
            raise NoResult(Reason.ERROR, f"{self.device.name}: slot {number} did not start")
        # From here on, and not only during the test: after a power cut it is the default
        # image that answers, and the test must not begin there.
        self.ssh.only = there.boot
        self._check_default(there)
        if ONCE in there.startup:
            raise NoResult(Reason.ERROR, f"{self.device.name}: {ONCE} is still there", repeat=False)
        self._remember_kernel(slot.kernel)
        self.slot = number
        if not there.note:
            self._remarks.append(
                f"the image in slot {number} does not mount the disk with the lock, so"
                " somebody who uses that image cannot see that a test is running"
            )
        self._settle()

    def _check_quiet(self):
        """Raise `busy` while something is written that a restart would cut off."""
        busy = [text for text in power.writing(self.ssh) if text.endswith("is running")]
        if busy:
            raise NoResult(Reason.BUSY, f"{self.device.name}: {'; '.join(busy)}")

    def _restart(self, seen):
        """Restart, wait for the next start, and return what the receiver says then."""
        self._saved = False
        try:
            self.ssh.ask(self.system.fill(RESTART), timeout=120)
        except NoConnection as error:
            if not error.started:
                raise
        there = self._wait_for_start(seen.boot)
        # Until it is extended, the clocks of other computers say whether the lock expired.
        with contextlib.suppress(NoResult):
            self._lock.extend()
        return there

    def _wait_for_start(self, boot=None):
        """Wait until the receiver answers, after another start than `boot`."""
        minutes = self.device.settings.get("start_minutes", START_MINUTES)
        end, last = time.monotonic() + minutes * 60, "it did not restart"
        while True:
            try:
                seen = self._look()
                if seen.boot != boot:
                    return seen
            except NoConnection as error:
                last = error.detail
            except (RuntimeError, KeyError, ValueError):  # it is going down: half an answer
                last = "it gave no complete answer"
            if time.monotonic() >= end:
                raise NoResult(
                    Reason.CONNECTION,
                    f"{self.device.name}: not back within {minutes} minutes: {last}",
                )
            time.sleep(PAUSE)

    def _settle(self):
        """Give the program the time to get to rest."""
        end = time.monotonic() + SETTLE_LIMIT
        while time.monotonic() < end:
            age = self._age()
            if age and age[0] >= health.JUST_STARTED:
                return
            time.sleep(PAUSE)

    # And back

    def _check_default(self, seen):
        """STARTUP is never written here. If it changed, a restart could end up anywhere."""
        wanted = seen.note.get("startup") or self._wanted
        if wanted and seen.sums.get(flash.STARTUP) != wanted:
            raise NoResult(
                Reason.NOT_RESTORED,
                f"{self.device.name}: {flash.STARTUP} is not what it was before the test, so the"
                " receiver is not restarted; it says now:"
                f" {seen.startup.get(flash.STARTUP, 'nothing')}",
            )

    def _finish_start(self):
        """Finish what an earlier round started, whoever that was. Return a remark."""
        seen = self._look()
        if not seen.note:
            return None  # another image may run, but then somebody chose that
        slot = seen.note.get("slot", "?")
        if not seen.at_home:
            try:  # somebody may use it as it is; its problems do not matter now
                self._check_free()
            except NoResult as error:
                raise NoResult(
                    error.reason,
                    f"the image in slot {slot} still runs, because an earlier round was cut off,"
                    f" and it is not restarted now: {error.detail}",
                ) from None
        self._away, self._wanted = True, None
        self._go_home()
        return (
            f"an earlier round was cut off while it used slot {slot}; the receiver runs its"
            " default image again"
        )

    def _go_home(self):
        """Bring the receiver back to its default image, whatever state it is in."""
        self.ssh.only = None
        cycled = False
        for _ in range(6):
            try:
                seen = self._look()
                self._lock.confirm()  # a restart would hit whoever has it now
            except NoConnection:
                try:
                    self._wait_for_start()
                except NoResult as error:
                    if cycled:
                        raise self._lost(error) from None
                    cycled = True
                    self._cycle(error)
                continue
            try:
                if ONCE in seen.startup:  # first: whatever else is wrong, it must not start again
                    self._remove_once(seen)
                self._check_default(seen)
                if seen.at_home:
                    if self._arrive(seen):
                        return
                    continue
            except NoConnection:
                continue
            self.save_logs()
            # A slot whose kernel cannot restart by itself needs the plug.
            try:
                self._restart(seen)
            except NoResult as error:
                if cycled:
                    raise self._lost(error) from None
                cycled = True
                self._cycle(error)
        raise NoResult(
            Reason.NOT_RESTORED, f"{self.device.name}: it does not start its default image"
        )

    def _remove_once(self, seen):
        """Take back a start that did not happen, if it is ours."""
        slot = seen.note.get("slot", "")
        name = seen.slots.get(int(slot)) if slot.isdigit() else None
        if name is None or seen.sums[ONCE] != seen.sums[name]:
            raise NoResult(
                Reason.NOT_RESTORED, f"{self.device.name}: there is a {ONCE} that is not ours"
            )
        self.ssh.ask(f"rm -f /boot/{ONCE} && sync")

    def _arrive(self, seen):
        """The default image runs. Leave it as it was, and forget the start.

        Return False when it restarted after all: a restart that we asked for before
        Ctrl-C can still come, and then it may have been too late to take it back.
        """
        self.ssh.ask(self.system.fill(WAKE), timeout=60)
        self._settle()
        now = self._look()
        if now.boot != seen.boot or ONCE in now.startup:
            return False
        if seen.note.get("asleep") == "yes":
            self._sleep()
        self.ssh.ask(f"rm -f {self._note} && sync")
        self._away, self.slot, self._wanted = False, None, None
        return True

    def _cycle(self, why):
        """Use the plug, for a receiver that does not answer any more."""
        plug = power.plug_of(self.device)
        if plug is None:
            raise self._lost(why)
        self._tell("it does not answer any more; switching its power off and on")
        try:
            plug.open()
            guard = power.Power(
                plug, self.ssh, self.before_power_off, lambda: power.check_device(self.device)
            )
            guard.cycle(lost=True)
        except power.PowerRefused as error:
            raise self._lost(NoResult(Reason.CONNECTION, str(error))) from None
        finally:
            plug.close()

    def before_power_off(self):
        self._lock.confirm()
        self.save_logs()

    def _tell(self, text):
        """Tell something now. The core asks for the remarks before it puts things back."""
        self.say(text)

    def _lost(self, error):
        return NoResult(
            Reason.NOT_RESTORED,
            f"{error.detail}. Switch the receiver off and on: it then starts its default image,"
            f" unless the kernel of the test image hangs before it removes {ONCE}. The next"
            " round finishes the rest",
        )

    def _try_to_go_home(self, error):
        """After a start that failed. The failure itself is what the user must see."""
        try:
            self._go_home()
        except (Exception, NoResult) as second:
            self.say(f"warning: it is not back in its default image: {second}")

    def _sleep(self):
        """Put the default image back in standby. The core asked for the remarks already."""
        if problem := self._fall_asleep():
            self._tell(problem)

    # Around the test, in the test image

    def cleaner(self):
        """Return what removes private things from a log of this receiver."""
        words = map(str, self.device.settings.get("private_words", ()))
        return logs.Cleaner([self.device.address, *words])

    def save_logs(self):
        """Keep the logs on this computer, before something is done that can lose them."""
        if self._saved:
            return
        mark = self._before["logs"] if self._before else None
        try:
            if mark is None:  # nobody knows what is new
                mark = {"files": {}, "boot": "", "uptime": "0"}
                found, _ = logs.fetch(self.ssh, self.system, mark, self.cleaner(), RECOVERY_LOG)
            else:
                found, _ = logs.fetch(self.ssh, self.system, mark, self.cleaner())
        except (Exception, NoResult) as error:
            self._tell(f"the logs could not be fetched before the restart: {error}")
            return
        folder = private_folder(
            self.work_dir / "logs" / time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        )
        for name, text in found.items():
            (folder / f"{name.strip('/').replace('/', '_')}.txt").write_text(text)
        self._saved = True

    def snapshot(self):
        if self.slot is None:
            return super().snapshot()
        # The state is that of the default image, before the start. A test image is
        # nobody's: what a test does to it stays.
        self._before = {**self._home, "logs": logs.mark(self.ssh, self.system)}
        return self._before

    def logs(self):
        self.ssh.only = None
        if self.slot is not None and self._look().at_home:
            self._remarks.append(
                "the receiver started its default image during the test, so the logs of the"
                " test image are only in its own slot"
            )
            return {}
        found = super().logs()
        self._saved = self.slot is not None
        return found

    # After the test

    def restore(self, before):
        if self._away:
            self._go_home()
        super().restore(before)

    def compare(self, before):
        if self._away:
            raise NoResult(
                Reason.NOT_RESTORED, f"{self.device.name} is not back in its default image"
            )
        return super().compare(before)

    def release(self):
        problem = None
        if self._away and self._round is not None:  # the test never started
            try:
                self._go_home()
            except (Exception, NoResult) as error:
                problem = error  # it says more than what goes wrong because of it
        try:
            super().release()
        finally:
            if problem is not None:
                raise problem

    def slots(self):
        """Return what is in every slot, read on the receiver: {slot: text}."""
        seen, login = self._look(), public_key(self.ssh.key_file)
        found = {}
        for number in seen.slots:
            folder, kernel = seen.place(number)
            slot = folder and inspect(self.ssh, folder, kernel, login)
            found[number] = slot.text if slot else "cannot be read"
        return found
