# SPDX-License-Identifier: GPL-2.0-or-later
"""A real receiver, reached with ssh. docs/receiver.md explains what happens in a round.

What it runs is up to its system, by default enigma2: docs/your-system.md.

For a safe test the lock is all that is written on the receiver. Before a reversible
test, undo.py keeps a copy there of what the test may change.
"""

import getpass
import os
import re
import shlex
import socket
import time
from pathlib import Path, PurePosixPath

from .. import backup, health, logs, rounds, state, storage
from ..config import ConfigError
from ..connect.ssh import Ssh
from ..lock import Lock
from ..needs import Impact
from ..outcome import NoResult, Reason
from ..secrets import HIDDEN
from ..systems import ProgramError, ProgramGone
from ..undo import RUNNING, TOO_OLD, Undo, left_behind
from ..wait import wait_until
from .base import Place, Result

# Exit codes that `cat` does not use.
READ = """\
file={file}
[ -e "$file" ] || exit 91
[ -d "$file" ] && exit 92
echo "$file" | grep -qiE {secret_file} && exit 93
case $file in /etc/*)
  grep -qiE {secret_text} "$file" && exit 93
  case $file in */settings) grep -qiE {secret_setting} "$file" && exit 93 ;; esac
esac
cat "$file"
"""

# How long the program has run, in seconds, and its number.
AGE = """\
read -r uptime rest </proc/uptime
for file in /proc/[0-9]*/comm; do
  read -r name <"$file" && [ "$name" = @PROGRAM@ ] || continue
  folder=${file%/comm}
  began=$(sed 's/.*) //' "$folder/stat" | cut -d ' ' -f 20)
  echo "$((${uptime%%.*} - began / 100)) ${folder##*/} $began"
  break
done 2>/dev/null
"""
START_LIMIT = 120
STANDBY_LIMIT = 30
TEST_PIN = "4711"
SETTLED = 15  # seconds that the program must run before we call it started


def because(name, setting, values):
    """Read a list of texts like "NAME because REASON"."""
    pairs = []
    for index, value in enumerate(values):
        what, _, why = str(value).partition(" because ")
        if not isinstance(value, str) or not what.strip() or not why.strip():
            raise ConfigError(
                f"devices.{name}.settings.{setting}[{index}]", 'must be like "NAME because REASON"'
            )
        pairs.append((what.strip(), why.strip()))
    return tuple(pairs)


def default_owner():
    try:
        return f"{getpass.getuser()} on {socket.gethostname()}"
    except (KeyError, OSError):  # a user without a name
        return socket.gethostname()


def default_work_dir():
    return os.environ.get("XDG_STATE_HOME") or "~/.local/state"


class ReceiverPlace(Place):
    receiver = True
    any_system = True
    settings = {
        "key_file": str,
        "known_hosts": str,
        "user": str,
        "port": int,
        "owner": str,
        "lock_dir": str,
        "lock_minutes": int,
        "single_image": bool,
        "min_free_mb": int,
        "quiet_minutes": int,
        "work_dir": str,
        "expected_changes": list,
        "known_messages": list,
        "private_words": list,
    }

    def __init__(self, device):
        super().__init__(device)
        HIDDEN.add_pin(TEST_PIN)  # from the start: then all output is cleaned, for any pin
        given = device.settings
        self._own_expected = because(
            device.name, "expected_changes", given.get("expected_changes", ())
        )
        self._known = because(device.name, "known_messages", given.get("known_messages", ()))
        self._ssh = None
        self._lock = self._round = self._before = None
        self._compared = self._backed_up = False
        self._remarks = []
        self._undo = None
        self._storage = None  # every file on the receiver before a safe test
        self._may_change = False  # whether the test said that it changes something
        self._files, self._versions = {}, {}  # what the test asks to put there
        self._python = False  # whether the test asks for Python inside the program
        self._began = None  # when the program started, if we did that
        self._quiet = 0  # until then the program changes things by itself

    @property
    def _expected(self):
        return (*self.system.expected, *self._own_expected)

    @property
    def crash_folders(self):
        return self.system.crash_folders

    # Choosing

    def properties(self):
        return self.system.properties()

    def has(self, need):
        return self.system.offers(need, self.device.settings) or super().has(need)

    # Settings

    def wrong(self, what, why):
        """Return the error to raise when something in devices.yaml or in a mark is not right."""
        return NoResult(Reason.ERROR, f"{self.device.name}: {what}: {why}", repeat=False)

    def path_of(self, name, default=None):
        """Return the setting with this name as a full path on this computer."""
        value = self.device.settings.get(name, default)
        if value is None:
            raise self.wrong(f"settings.{name}", "is missing")
        path = Path(value).expanduser()
        if not path.is_absolute():
            raise self.wrong(f"settings.{name}", "must be a full path, or start with ~")
        return path

    @property
    def ssh(self):
        """The connection. Making it does not contact the receiver yet."""
        if self._ssh is None:
            given = self.device.settings
            if self.device.address is None:
                raise self.wrong("address", "is missing")
            files = {}
            for name in ("key_file", "known_hosts"):
                files[name] = self.path_of(name)
                if not files[name].is_file():
                    raise self.wrong(f"settings.{name}", "there is no such file")
            self._ssh = Ssh(
                self.device.name,
                self.device.address,
                **files,
                user=given.get("user", "root"),
                port=given.get("port", 22),
            )
        return self._ssh

    @property
    def work_dir(self):
        """Where the backups and unfinished rounds of this receiver are."""
        path = self.path_of("work_dir", Path(default_work_dir()) / "dvb-testfarm").resolve()
        if any((folder / ".git").exists() for folder in (path, *path.parents)):
            raise self.wrong("settings.work_dir", "is inside a git repository; keep it elsewhere")
        return path / self.device.name

    def _new_lock(self):
        given = self.device.settings
        folder, minutes = given.get("lock_dir", "/etc"), given.get("lock_minutes", 15)
        if not folder.startswith("/"):
            raise self.wrong("settings.lock_dir", "must be a full path")
        if minutes < 1:
            raise self.wrong("settings.lock_minutes", "must be 1 or more")
        owner = given.get("owner") or default_owner()
        return Lock(self.ssh, owner, folder, minutes * 60, given.get("single_image", False))

    # Before the test

    def prepare(self, needs, test):
        if needs.impact is not None and needs.impact > Impact.REVERSIBLE:
            raise self.wrong(
                "this test is disruptive", "this version runs no such tests on a receiver"
            )
        self._remarks, self._compared, self._before = [], False, None
        self._undo, self._files, self._versions = None, {}, {}
        self._storage = None
        self._reversible = self._may_change = needs.impact == Impact.REVERSIBLE
        asked = {need.name for need in needs.must}
        self._python = self.system.python_need in asked
        if asked & set(self.system.file_needs):
            if not self._reversible:
                raise self.wrong(
                    f"this test puts files on the receiver and starts {self.system.name} again",
                    'state impact="reversible"',
                )
            self._files, self._versions = self.system.files_for(needs, self)
        lock, folder = self._new_lock(), self.work_dir
        earlier = rounds.unfinished(folder / "rounds")
        try:
            self._round = rounds.Round(folder / "rounds", lock.id, test)
            self._lock = lock
            self.ssh.round = lock.id
            remark = lock.acquire(self.device.max_wait, [old.id for old in earlier])
            if remark:
                self._remarks.append(remark)
            self._put_back_earlier()
            while earlier:
                self._remarks.append(self._finish(earlier[0]))
                earlier.pop(0).end()
        finally:
            for old in earlier:
                old.leave()
        if not self._backed_up:
            backup.make(self.ssh, self.system, folder / "backups")
            self._backed_up = True
        # After a start of ours, the test before this one or the end of an earlier round.
        time.sleep(max(0, self._quiet - time.monotonic()))

    def _put_back_earlier(self):
        """Put back what a round changed that was cut off, whoever started it."""
        for id, (begin, standby) in left_behind(self.ssh).items():
            undo = Undo(self.ssh, id, self.system)
            self._check_free()  # the program stops for this
            self.ssh.stop_round(id)
            if abs(time.time() - begin) > TOO_OLD:
                raise self.wrong(
                    "a test of more than a day ago was cut off, and its changes are still there",
                    "somebody may have changed settings since then. On the receiver, run"
                    f" `sh {undo.folder}/restore.sh` to go back to before that test, and then"
                    f" remove {undo.folder}",
                )
            undo.restore()
            self._wait_until_started()
            self._put_in_standby(standby)
            self._remarks.append(
                "an earlier round changed something and was cut off; that is put back now"
            )

    def _check_free(self):
        """Raise `busy` when somebody needs the receiver. Its problems do not matter now."""
        health.check(self.ssh, self.system, 0, self.device.settings.get("quiet_minutes", 30))

    def _finish(self, old):
        """Finish a round that was cut off: stop it, compare, and tell about it."""
        self.ssh.stop_round(old.id)
        text = f"the earlier round of {old.test} was cut off; its lock is cleaned up; "
        if old.before is None:
            return text + "it had not started the test yet"
        self._put_in_standby(old.before.get("standby"))
        before = old.before["state"]
        if changed := self._differences(before):
            return text + f"this is not as it was before that round: {', '.join(changed)}"
        return text + "everything is as it was before that round"

    def health(self):
        given = self.device.settings
        return health.check(
            self.ssh,
            self.system,
            min_free_mb=given.get("min_free_mb", 10),
            quiet_minutes=given.get("quiet_minutes", 30),
        )

    def versions(self):
        answer = {**self.system.versions(self.ssh.ask), **self._versions}
        return {name: value for name, value in answer.items() if value}

    def snapshot(self):
        self._before = {
            # Also for a safe test: it may not change anything, so a change in a program
            # or in the system (by dut.run or OpenWebif) must show up. Size and time, cheap.
            "state": state.record(self.ssh, self.system, installed=True),
            "logs": logs.mark(self.ssh, self.system),
            "standby": self._asleep() if self._reversible else None,
        }
        self._round.save(self._before)
        if self._reversible:
            self._undo = Undo(self.ssh, self._round.id, self.system)
            try:
                self._undo.begin(self._before["standby"])
                self._install_first()
            except BaseException:  # nobody calls `restore` when this step fails
                self.restore(self._before)
                raise
        else:
            self._storage = storage.record(self.ssh)
        return self._before

    def _install_first(self):
        """Put what the test asks for in place, with one start of the program for all of it."""
        if self._files:
            self.stop_program()
            self._undo.install(self._files)
            self.start_program()

    def _asleep(self):
        return self.asleep()

    def _fall_asleep(self):
        """Put it in standby if it is on. Return what went wrong, or an empty text."""
        if self._asleep() is not False:
            return ""
        try:
            self.system.sleep(self)
            wait_until(self._asleep, STANDBY_LIMIT, "standby")
        except (ProgramError, TimeoutError) as error:
            return f"it could not be put in standby: {error}"
        return ""

    def _put_in_standby(self, before):
        """After a start the program is on. If it was not, put it back; `compare` checks it."""
        if before and (problem := self._fall_asleep()):
            self._remarks.append(problem)

    # After the test

    def logs(self):
        if self._before is None:  # the round did not get that far
            return {}
        cleaner = logs.Cleaner(
            [self.device.address, *map(str, self.device.settings.get("private_words", ()))]
        )
        before = dict(self._before["logs"])
        if self._began and "program" in before:  # it was us who started it
            before["program"] = self._began
        found, happened = logs.fetch(self.ssh, self.system, before, cleaner)
        self._remarks += happened + logs.errors(found, self._known)
        return found

    def remarks(self):
        try:
            self._remarks += self._changed_elsewhere()
        except (Exception, NoResult) as error:
            self._remarks.append(f"it is not known what else changed: {error}")
        remarks, self._remarks = self._remarks, []
        return remarks

    def _changed_elsewhere(self):
        """Return what changed and is not put back, as texts for a person."""
        ours = (self._lock.path, f"{self._lock.path}.new")
        if self._undo is not None:
            return self._undo.unexpected(self._expected, ours)
        if self._storage is None:
            return []
        found = self._before["state"]["found"]
        compared = {name.removeprefix("file:") for name in found if name.startswith("file:")}
        compared.add(self.system.settings_file)
        now = storage.record(self.ssh)
        return storage.changes(self._storage, now, self.system, compared, self._expected, ours)

    def restore(self, before):
        """Put back what a reversible test may have changed. A safe test changes nothing.

        The program always starts again: a setting that changed in its memory only cannot
        be seen from outside.
        """
        if self._undo is None:
            return
        self._python = False
        self._lock.confirm()  # putting back stops the program of whoever has it now
        self._undo.restore()
        self._undo = None
        self._wait_until_started()
        self._put_in_standby(before["standby"])
        self._began = None

    def compare(self, before):
        changed = self._differences(before["state"])
        self._compared = True
        return changed

    def _differences(self, before):
        now = state.record(self.ssh, self.system, before["salt"], before.get("installed", False))
        return state.differences(before, now, self._expected)

    def release(self):
        round, self._round = self._round, None
        if round is None:
            return
        done = self._compared or round.before is None
        done = done and self._undo is None
        self._undo = None
        try:
            self._lock.release()
        except (NoResult, KeyboardInterrupt):  # the lock may be there; a next round finishes this
            done = False
            raise
        finally:
            round.end() if done else round.leave()

    # For the test

    def run(self, command, timeout=30):
        if isinstance(command, str):
            raise TypeError('a command is a list of words, like ["uname", "-m"]')
        words = [str(word) for word in command]
        self.check_allowed(PurePosixPath(words[0]).name)
        answer = self.ssh.call(shlex.join(words), timeout)
        return Result(answer.code, answer.text, answer.stderr.decode(errors="replace"))

    def read(self, path):
        script = READ.format(
            file=shlex.quote(str(path)),
            secret_file=state.quoted(state.SECRET_FILE),
            secret_text=state.quoted(state.SECRET_TEXT),
            secret_setting=state.quoted(state.SECRET_SETTING),
        )
        answer = self.ssh.call(script, timeout=60)
        if answer.code == 91:
            raise FileNotFoundError(f"{path}: there is no such file on {self.device.name}")
        if answer.code == 92:
            raise IsADirectoryError(f"{path} is a directory")
        if answer.code == 93:
            raise PermissionError(
                f"{path} may hold a secret, and those stay on the receiver;"
                " use `run` with grep to get only the line you need"
            )
        if answer.code:
            raise OSError(f"{path}: {answer.stderr.decode(errors='replace').strip()}")
        return answer.stdout

    def _change(self):
        """Return what puts changes back. A safe test has nothing like that."""
        if self._undo is None:
            raise PermissionError(
                "a test that changes something on a receiver must say so:"
                ' @pytest.mark.dut(impact="reversible")'
            )
        return self._undo

    def check_change(self, what):
        """Raise an error when the test did not say that it changes something."""
        if not self._may_change:
            raise PermissionError(
                f"{what} may change something on a receiver, so the test must say so:"
                ' @pytest.mark.dut(impact="reversible")'
            )

    def write(self, path, data):
        self._change().write(path, data)

    def keep(self, path):
        """Say that a command is going to change this file, so that it is put back."""
        self._change().keep(path)

    def cover(self, path):
        """Put a copy over a file, and leave the file itself alone.

        What the program or a test writes there goes to the copy. The copy goes away after
        the test, and also when the receiver restarts. Use it for the files that the
        receiver needs to be reached, such as those of the network.
        """
        self._change().cover(path)

    # Standby and parental control. How is up to the system.

    def asleep(self):
        """Tell whether it is in standby. None: it does not say."""
        return self.system.asleep(self)

    def sleep(self):
        """Put it in standby, and wait until it is."""
        self._switch(True, self.system.sleep, "put in standby")

    def wake(self):
        """Take it out of standby, and wait until it is on."""
        self._switch(False, self.system.wake, "woken")

    def _switch(self, asleep, ask, what):
        self._change()
        now = self.asleep()
        if now is None:
            raise self.system.error(
                f"{self.system.name} does not say whether it is in standby, so it is not {what}"
            )
        if now is asleep:
            return
        try:
            ask(self)
            wait_until(lambda: self.asleep() is asleep, STANDBY_LIMIT, "that")
        except (ProgramError, TimeoutError) as error:
            raise self.system.error(f"it could not be {what}: {error}") from None

    def protected(self):
        """Tell whether parental control is on. None: it does not say."""
        return self.system.protected(self)

    def protect(self, services, pin=TEST_PIN, menus=()):
        """Turn on parental control for the rest of this test.

        `services` and `menus` are lists, with names as the system has them; nothing else is
        behind the pin. What the owner had set comes back after the test, like all settings.
        """
        self._change()
        for names in (services, menus):
            if isinstance(names, str):
                raise TypeError(f"this must be a list of names: {names!r}")
        if not services and not menus:
            raise ValueError("there is nothing to protect: name a service or a menu")
        if not isinstance(pin, str) or not re.fullmatch("[0-9]{4,}", pin):
            raise ValueError("a pin is a text of at least four digits")
        HIDDEN.add_pin(pin)
        try:
            self.system.protect(self, tuple(services), pin, tuple(menus))
        except ProgramError as error:
            raise self.system.error(f"parental control could not be set: {error}") from None

    # The program

    def python(self, source, timeout=60):
        """Run Python inside the program and return what the code puts in `result`.

        In enigma2 `session` is there too. Ask for it with the need `enigma2.python`.
        """
        if self.system.python_need is None:
            raise NotImplementedError(f"{self.system.name} cannot run Python")
        if not self._python or self._undo is None:
            raise RuntimeError(f"ask for this with the need `{self.system.python_need}`")
        try:
            answer = self.system.python(self.ssh, source, timeout, START_LIMIT)
        except ProgramGone as error:
            self._pid = None
            raise self.system.error(f"{error}; the logs of the device may say why") from None
        pid, self._pid = self._pid, answer["pid"]
        if pid not in (None, answer["pid"]):
            raise self.system.error(
                f"{self.system.name} ended and was started again, but not by this test"
            )
        if "error" in answer:
            raise self.system.error(f"in {self.system.name}:\n{answer['error']}")
        return answer["result"]

    _pid = None

    def _age(self):
        """Return how long it has run, its number and when it began; None without it."""
        answer = self.ssh.ask(self.system.fill(AGE)).split()
        return tuple(map(int, answer)) if answer else None

    def stop_program(self):
        """Stop it in the usual way: enigma2 saves its settings and channel lists then."""
        self._change()
        script = self.system.fill(RUNNING) + "stop_program || true\n"
        if problem := self.ssh.ask(script, timeout=90).strip():
            raise NoResult(Reason.ERROR, f"{self.device.name}: {problem}")
        self._pid = None

    def start_program(self):
        """Start it, and wait until it runs."""
        self._change()
        self.ssh.ask(f"{self.system.start}\n")
        self._wait_until_started()

    # The older names. They do the same.

    def stop_enigma2(self):
        self.stop_program()

    def start_enigma2(self):
        self.start_program()

    def restart(self):
        """Stop the program in the usual way, and start it again."""
        self.stop_program()
        self.start_program()

    def _wait_until_started(self):
        def started():
            age = self._age()
            return age if age and age[0] >= SETTLED else None

        what = f"{self.system.name} to start"
        try:
            _, self._pid, began = wait_until(started, START_LIMIT, what, interval=2)
        except TimeoutError as error:
            raise self.system.error(f"{error}; it may be ending again and again") from None
        self._began = str(began)
        self._quiet = time.monotonic() + health.JUST_STARTED
        if self._python and self._undo is not None:
            self.system.python(self.ssh, "", 30, START_LIMIT)

    # A build of your own

    def install(self, folder):
        """Put a build of your own in place of what the image has, and start it.

        `folder` is on your computer and looks like the receiver: `make install
        DESTDIR=folder` makes it. All of it goes to the receiver, so also the parts that
        belong to the build. The originals come back after the test.
        """
        undo, folder, files = self._change(), Path(folder), {}
        for path in sorted(folder.rglob("*")):
            if path.is_file():  # of a link: what it points to
                name = f"/{path.relative_to(folder).as_posix()}"
                files[name] = (path.read_bytes(), path.stat().st_mode & 0o777)
        if not files:
            raise ValueError(f"{folder}: there are no files in it")
        if problem := self.system.build_problem(files):
            raise ValueError(f"{folder}: {problem}")
        self.stop_program()
        undo.install(files)
        if problem := self.system.build_problem(files, self.ssh.ask):
            raise ValueError(f"{folder}: {problem}")
        self.start_program()
