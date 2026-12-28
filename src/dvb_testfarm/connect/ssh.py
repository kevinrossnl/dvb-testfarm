# SPDX-License-Identifier: GPL-2.0-or-later
"""Run a script on a receiver with the program ssh.

The host key of the receiver must be in the known_hosts file of the user. An
unknown or changed key is refused and never added. Nothing here needs more of
the receiver than a login with a key and `sh`.
"""

import contextlib
import hashlib
import re
import secrets
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ..outcome import NoResult, Reason

CONNECT = 10  # seconds to get a connection
# These are in the environment of everything we start, to find it again. The shell
# gets them when it starts: a shell can run a command such as `sleep` by itself,
# and then only the environment it started with can be seen.
RUN = "DVB_TESTFARM_RUN"
ROUND = "DVB_TESTFARM_ROUND"

# Tools of the system are not always in the path of a login without a terminal.
# The script arrives as one function, so that half of it never runs.
SCRIPT = """\
main() {{
{script}
}}
PATH=$PATH:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
export PATH
echo {token} start >&2
( main ) </dev/null
echo {token} end $? >&2
"""

# Here the input of ssh is the file itself, so the script goes in the command.
PUT = """\
PATH=$PATH:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
file={path}
echo {token} start >&2
(
  umask 077
  cat >"$file.part" && [ "$(wc -c <"$file.part")" -eq {size} ] &&
    [ "$(md5sum <"$file.part" | cut -c 1-32)" = {md5} ] && mv -f "$file.part" "$file" ||
    {{ rm -f "$file.part"; exit 1; }}
)
echo {token} end $? >&2
"""

STOP = """\
for signal in TERM KILL; do
  found=
  for file in $(grep -l {name}={value} /proc/[0-9]*/environ 2>/dev/null); do
    file=${{file#/proc/}}
    kill -$signal ${{file%/environ}} 2>/dev/null && found=1
  done
  [ -n "$found" ] || break
  sleep 1
done
"""

HOST_KEY = (
    "the host key of the receiver is unknown or has changed, so the connection was refused;"
    " check the key by hand and put it in the known_hosts file yourself"
)
# What ssh says, and what we say. Its own words hold the address.
FAILURES = (
    (r"host key verification failed|host identification has changed|no .*host key is known", 0),
    (r"permission denied|too many authentication failures", 1),
)
ANSWERS = (HOST_KEY, "the receiver refused the login key (or ssh could not use the key file)")


class NoConnection(NoResult):
    """There is no connection. `started` tells whether the script may have run."""

    def __init__(self, detail, started, repeat=None):
        self.started = started
        super().__init__(Reason.CONNECTION, detail, repeat)


@dataclass(frozen=True)
class Answer:
    code: int
    stdout: bytes
    stderr: bytes

    @property
    def text(self):
        return self.stdout.decode(errors="replace")


class Ssh:
    """The connection to one receiver. Every call is a login of its own."""

    def __init__(self, name, address, key_file, known_hosts, user="root", port=22):
        self.name = name  # for messages, instead of the address
        self.address = address
        self.key_file = Path(key_file)
        self.known_hosts = Path(known_hosts)
        self.user = user
        self.port = port
        self.round = "none"  # the id of the round that is going on

    def _command(self, token, start="sh"):
        options = {
            "BatchMode": "yes",  # never ask
            "StrictHostKeyChecking": "yes",
            "UserKnownHostsFile": f'"{self.known_hosts}"',
            "GlobalKnownHostsFile": "/dev/null",
            "UpdateHostKeys": "no",
            "VerifyHostKeyDNS": "no",
            "IdentitiesOnly": "yes",
            "IdentityAgent": "none",
            "PreferredAuthentications": "publickey",
            "PasswordAuthentication": "no",
            "ForwardAgent": "no",
            "ClearAllForwardings": "yes",
            "ConnectTimeout": CONNECT,
            "ServerAliveInterval": 5,
            "ServerAliveCountMax": 3,
            "LogLevel": "ERROR",
        }
        program = shutil.which("ssh")
        if program is None:
            raise NoResult(Reason.ERROR, "the program ssh is not installed on this computer")
        # -F none: the settings of the user must not weaken this.
        command = [program, "-F", "none", "-T", "-l", self.user, "-p", str(self.port)]
        command += ["-i", str(self.key_file)]
        for option, value in options.items():
            command += ["-o", f"{option}={value}"]
        return [*command, "--", self.address, f"{RUN}={token} {ROUND}={self.round} {start}"]

    @staticmethod
    def _wrap(script, token):
        return SCRIPT.format(script=script, token=token).encode()

    def call(self, script, timeout=30):
        """Run a script and return its Answer.

        Raises NoConnection when there is no complete answer, and TimeoutError
        after `timeout` seconds, the time to connect included. What the script
        started on the receiver is then stopped, and also after Ctrl-C.
        """
        token = "dvbtf" + secrets.token_hex(8)
        return self._run(token, self._command(token), self._wrap(script, token), timeout)

    def _run(self, token, command, input, timeout):
        try:
            done = subprocess.run(command, input=input, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            self._stop(token)
            raise TimeoutError(f"{self.name}: no answer within {timeout:g} s") from None
        except KeyboardInterrupt:
            self._stop(token)
            raise

        mark = re.escape(token.encode())
        started = re.search(mark + rb" start\n", done.stderr)
        ended = re.search(mark + rb" end (\d+)\n", done.stderr)
        if not ended:
            raise self._no_connection(done.stderr.decode(errors="replace"), bool(started))
        stderr = re.sub(mark + rb" (start|end \d+)\n", b"", done.stderr)
        return Answer(int(ended[1]), done.stdout, stderr)

    def ask(self, script, timeout=30):
        """Return what a script of our own prints. It must not fail."""
        try:
            answer = self.call(script, timeout)
        except TimeoutError as error:
            raise NoConnection(str(error), started=True) from None
        if answer.code:
            raise RuntimeError(
                f"a check on the receiver ended with code {answer.code}:"
                f" {answer.stderr.decode(errors='replace').strip()[-300:]}"
            )
        return answer.text

    def put(self, path, data, timeout=120):
        """Write bytes to a file of our own. It is only there when all of it arrived."""
        token = "dvbtf" + secrets.token_hex(8)
        script = PUT.format(
            token=token,
            path=shlex.quote(str(path)),
            size=len(data),
            md5=hashlib.md5(data, usedforsecurity=False).hexdigest(),
        )
        try:
            answer = self._run(
                token, self._command(token, f"sh -c {shlex.quote(script)}"), data, timeout
            )
        except TimeoutError as error:
            raise NoConnection(str(error), started=True) from None
        if answer.code:
            raise OSError(
                f"{self.name}: {path} did not arrive:"
                f" {answer.stderr.decode(errors='replace').strip() or 'the content differs'}"
            )

    def stop_round(self, round):
        """Stop what an earlier round left running on the receiver."""
        self.ask(STOP.format(name=ROUND, value=round))

    def _no_connection(self, said, started):
        if started:
            return NoConnection(f"{self.name}: the connection was lost", started=True)
        for pattern, index in FAILURES:
            if re.search(pattern, said, re.IGNORECASE):
                return NoConnection(f"{self.name}: {ANSWERS[index]}", started=False, repeat=False)
        return NoConnection(f"{self.name}: the receiver does not answer on ssh", started=False)

    def _stop(self, token):
        """Stop what is still running. Without a connection there is nothing to stop."""
        with contextlib.suppress(Exception, NoResult):
            subprocess.run(
                self._command("dvbtfstop"),
                input=self._wrap(STOP.format(name=RUN, value=token), "dvbtfstop"),
                capture_output=True,
                timeout=CONNECT + 5,
            )
