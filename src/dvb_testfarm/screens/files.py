# SPDX-License-Identifier: GPL-2.0-or-later
"""Prepare files on the device for a test, broken ones too, and put everything back.

What was there is moved to a hidden folder next to it. That is one step on the
same disk: the owner, the rights and the time stay, and a power cut loses nothing.
"""

import os
import re
import shlex
from pathlib import PurePosixPath

from ..outcome import NoResult, Reason

KEPT = ".dvb-testfarm-kept"
SETTING = re.compile(r"[A-Za-z0-9_.-]+")
NO_TEXT = b"\xff\xfe\x00\x80\xc3("  # not UTF-8, in several ways

# Prints one line that says what a path is: missing, or its owner, rights, size,
# time and number on the disk, and the sum of a file.
FINGERPRINT = """\
if [ -e {path} ] || [ -L {path} ]; then
  stat -c '%F %a %u %g %s %Y %i' {path} && if [ -f {path} ]; then md5sum <{path}; fi
else echo missing; fi"""


def shell(path):
    """Quote a path for the shell. Bytes may hold anything but a zero or a new line."""
    if isinstance(path, bytes):
        try:
            path = path.decode("ascii")
        except UnicodeDecodeError:
            octal = "".join(f"\\0{byte:03o}" for byte in path)
            return f"\"$(printf '%b' '{octal}')\""
    return shlex.quote(path)


def parent(path):
    """Return the folder of a path, and its name, in the type it came in."""
    slash = b"/" if isinstance(path, bytes) else "/"
    folder, _, name = path.rpartition(slash)
    return folder or slash, name


def first(count):
    """Return the shell that prints the first bytes. The `head` of OpenPLi knows only lines."""
    return f"dd if={{kept}} bs=1 count={count} 2>/dev/null"


def check(path):
    text = path.decode("latin-1") if isinstance(path, bytes) else path
    if not isinstance(text, str):
        raise TypeError("a path must be text or bytes")
    pure = PurePosixPath(text)
    if not pure.is_absolute() or ".." in pure.parts or len(pure.parts) < 3 or "\n" in text:
        raise ValueError(f"not a path of a file that a test may change: {path!r}")
    return path if isinstance(path, bytes) else str(pure)


class Files:
    """The files that one test prepares."""

    def __init__(self, dut, check_allowed=lambda: None):
        self.dut = dut
        self.check_allowed = check_allowed  # raises when the test may not change anything
        self._changed = {}  # path: fingerprint before the test

    def _run(self, script):
        done = self.dut.run(["sh", "-c", script], timeout=60)
        if done.code:
            raise OSError(done.stderr.strip() or f"exit code {done.code}")
        return done.stdout

    def _fingerprint(self, path):
        return self._run(FINGERPRINT.format(path=shell(path)))

    def _keep(self, path):
        """Put aside what is at this path, once. Return the path of the kept one."""
        path = check(path)
        folder, name = parent(path)
        kept = f"{shell(folder)}/{KEPT}/{shell(name)}"
        if path in self._changed:
            return kept
        self.check_allowed()
        found = self._run(
            f"[ ! -e {shell(folder)}/{KEPT} ] || echo busy\n{FINGERPRINT.format(path=shell(path))}"
        )
        mine = any(os.fsencode(parent(other)[0]) == os.fsencode(folder) for other in self._changed)
        if found.startswith("busy\n"):
            if not mine:
                raise NoResult(
                    Reason.NOT_RESTORED,
                    f"an earlier test left files in {folder!r}, folder {KEPT}; put them back first",
                )
            found = found.removeprefix("busy\n")
        self._changed[path] = found
        if found != "missing\n":
            self._run(f"mkdir -p {shell(folder)}/{KEPT} && mv {shell(path)} {kept}")
        return kept

    def _make_folder(self, folder):
        """Make the folders that are missing, and remember the first one."""
        missing = []
        while self._fingerprint(folder) == "missing\n":
            missing.append(folder)
            folder = parent(folder)[0]
        if missing:
            self._keep(missing[-1])
            self._run(f"mkdir -p {shell(missing[0])}")

    # For the test

    def put(self, path, data):
        """Write a file, instead of what is there."""
        path = check(path)
        folder, _ = parent(path)
        self._make_folder(folder)
        self._keep(path)
        # `write` takes a name that is text, so go through one that is.
        if isinstance(path, bytes):
            self.dut.write("/tmp/dvb-testfarm-new", data)
            self._run(f"mv /tmp/dvb-testfarm-new {shell(path)}")
        else:
            self.dut.write(path, data)

    def remove(self, path):
        """Take a file or a folder away. Without it there is nothing to test, so it must exist."""
        path = check(path)
        self._keep(path)
        if self._changed[path] == "missing\n":
            raise FileNotFoundError(f"{path!r} is not there, so it cannot be taken away")
        self._run(f"rm -rf {shell(path)}")  # what the test itself put there

    def cut(self, path, keep):
        """Keep only the first `keep` bytes of a file."""
        self._rewrite(path, first(int(keep)))

    def damage(self, path):
        """Replace a few bytes in the middle of a file by bytes that are not text."""
        octal = "".join(f"\\0{byte:03o}" for byte in NO_TEXT)
        self._rewrite(
            path,
            f"half=$(($(wc -c <{{kept}}) / 2)); {first('$half')}; printf '%b' '{octal}';"
            f" tail -c +$((half + {len(NO_TEXT) + 1})) {{kept}}",
        )

    def settings(self, path, values):
        """Change lines of a settings file. It is not read here: it may hold secrets.

        It starts from the file as it is now, with what enigma2 saved since an earlier call.
        """
        for name, value in values.items():
            if not SETTING.fullmatch(name) or "\n" in str(value):
                raise ValueError(f"not a setting: {name!r}")
        names = "|".join(re.escape(name) for name in values)
        lines = " ".join(shlex.quote(f"{name}={value}") for name, value in values.items())
        old = f"grep -vE {shlex.quote(f'^({names})=')} {{kept}} || true" if values else "cat {kept}"
        new = f"; printf '%s\\n' {lines}" if values else ""
        path = check(path)
        if path in self._changed and self._fingerprint(path) != "missing\n":
            now, target = "/tmp/dvb-testfarm-now", shell(path)
            script = (old + new).replace("{kept}", now)
            self._run(f"cp -p {target} {now} && {{ {script}; }} >{target} && rm -f {now}")
            return
        self._rewrite(path, old + new, may_be_missing=True)

    def _rewrite(self, path, script, may_be_missing=False):
        """Make the file again from the kept one. It keeps its owner and rights."""
        path = check(path)
        kept, target = self._keep(path), shell(path)
        missing = self._changed[path] == "missing\n"
        if missing and not may_be_missing:
            raise FileNotFoundError(f"{path!r} is not there, so it cannot be broken")
        if missing:
            kept = "/dev/null"
        else:
            self._run(f"cp -p {kept} {target}")
        self._run(f"{{ {script.replace('{kept}', kept)}; }} >{target}")

    # After the test

    @property
    def changed(self):
        return list(self._changed)

    def put_back(self):
        """Put everything back and check it."""
        different = []
        for path, before in reversed(self._changed.items()):
            folder, name = parent(path)
            kept = f"{shell(folder)}/{KEPT}"
            try:
                script = f"rm -rf {shell(path)}"
                if before != "missing\n":
                    # Only remove what is there now when the old one is really there.
                    old = f"{kept}/{shell(name)}"
                    script = f"[ -e {old} ] || [ -L {old} ] || exit 9\n{script} && mv {old}"
                    script += f" {shell(path)}"
                self._run(f"{script}\nrmdir {kept} 2>/dev/null || true")
                same = self._fingerprint(path) == before
            except OSError:
                same = False
            if not same:
                different.append(repr(path))
        self._changed = {}
        if different:
            raise NoResult(Reason.NOT_RESTORED, f"not as before the test: {', '.join(different)}")
