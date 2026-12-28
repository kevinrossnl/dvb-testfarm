# SPDX-License-Identifier: GPL-2.0-or-later
"""Stands in for the program ssh and for the receiver behind it.

It checks the host key and the login key like ssh does, and then runs the
script in a shell on this computer. Paths of the receiver are looked up in a
directory that belongs to the test.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

HOME = Path(os.environ["FAKE_RECEIVER"])
ROOT = HOME / "root"
# The processes of this computer are only looked at to stop a command.
PATHS = re.compile(
    rb"(?<![\w.}/#!])/(?=(\.version|etc|home|media|var|s?bin|usr/(?:lib|share|s?bin)|boot|tmp|lib/ld-|proc(?!/\[0-9\]\*/environ))\b)"
)


def refuse(text):
    sys.stderr.write(text + "\n")
    sys.exit(255)


def lose_answer():
    file = HOME / "lost"
    if not file.exists():
        return False
    left = int(file.read_text())  # so many answers still come through
    file.write_text(str(max(0, left - 1)))
    return left == 0


def main():
    options, words = {}, []
    arguments = iter(sys.argv[1:])
    for argument in arguments:
        if argument == "-o":
            name, _, value = next(arguments).partition("=")
            options.setdefault(name, value.strip('"'))
        elif argument in ("-F", "-i", "-l", "-p"):
            options[argument] = next(arguments)
        elif not argument.startswith("-"):
            words.append(argument)
    address, command = words
    with (HOME / "calls.jsonl").open("a") as calls:
        calls.write(json.dumps(options) + "\n")

    if (HOME / "down").exists():
        refuse(f"ssh: connect to host {address} port 22: Connection refused")
    assert options["StrictHostKeyChecking"] == "yes"
    known = [line.split() for line in Path(options["UserKnownHostsFile"]).read_text().splitlines()]
    keys = [key for host, _, key in known if host == address]
    if (HOME / "hostkey").read_text() not in keys:
        refuse("Host key verification failed.")
    if Path(options["-i"]).read_text() != (HOME / "login").read_text():
        refuse(f"{options['-l']}@{address}: Permission denied (publickey).")

    root = os.fsencode(ROOT)
    script = sys.stdin.buffer.read()
    if command.endswith(" sh"):
        script = PATHS.sub(root + b"/", script)
        script = script.replace(b"cd / ", b"cd " + root + b" ")
    else:  # the script is in the command, and this is a file
        command = PATHS.sub(root + b"/", command.encode()).decode()
    env = {"PATH": f"{HOME / 'bin'}:{os.environ['FAKE_PATH']}", "HOME": str(ROOT / "home/root")}
    done = subprocess.run(
        [*json.loads(os.environ["FAKE_SHELL"]), "-c", command],
        input=script,
        env=env,
        cwd=ROOT,
        capture_output=True,
    )
    if lose_answer():
        sys.stderr.buffer.write(done.stderr[: done.stderr.index(b"\n") + 1])
        refuse(f"Connection to {address} closed by remote host.")
    sys.stdout.buffer.write(done.stdout.replace(root, b""))
    sys.stderr.buffer.write(done.stderr.replace(root, b""))
    sys.exit(done.returncode)


main()
