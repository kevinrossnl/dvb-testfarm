# SPDX-License-Identifier: GPL-2.0-or-later
"""Starts, stops and asks VDR, inside its container.

Usage: vdr.py serve          the main process: starts VDR, says `ready` or `failed: why`, and
                             ends when its input is closed, and the container with it
       vdr.py start          start VDR and wait until it answers
       vdr.py stop           stop it in the usual way; harmless when it does not run
       vdr.py ask COMMAND    print the answer of VDR to an SVDRP command
"""

import contextlib
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

PORT = 6419
LOG = Path("/tmp/vdr.log")
PRINTED = Path("/tmp/vdr.out")
LIMIT = 60
LISTENS = b"listening on port"  # it has read its files by then
VDR = [
    *("vdr", "--user=root", "--no-kbd", "--log=3"),
    *("--video=/tmp/video", "--cachedir=/tmp/cache", "--epgfile=-"),
    "--plugin=satip --devices=1 --server=127.0.0.1|DVBS2-1|none",
]


class Refused(Exception):
    """VDR answers that it will not do this."""


def ask(command):
    """Return the lines of the answer, as bytes and without their codes."""
    if len(command.splitlines()) != 1:
        raise ValueError("a command is one line")
    with socket.create_connection(("127.0.0.1", PORT), 10) as connection:
        connection.settimeout(LIMIT)
        file = connection.makefile("rb")

        def answer():
            lines = []
            while True:
                line = file.readline()
                if not line.endswith(b"\n"):
                    raise ConnectionError("VDR ended the connection")
                line = line.rstrip(b"\r\n")
                lines.append(line[4:])
                if line[3:4] != b"-":
                    if line[:1] in b"45":
                        raise Refused(line.decode(errors="replace"))
                    return lines

        answer()  # it says who it is
        connection.sendall(command.encode(errors="surrogateescape") + b"\r\n")
        lines = answer()
        connection.sendall(b"QUIT\r\n")
        answer()
        return lines


def running():
    """Return the processes of VDR that did not end."""
    found = []
    for folder in Path("/proc").glob("[0-9]*"):
        with contextlib.suppress(OSError):
            name, _, rest = (folder / "stat").read_text().partition("(")[2].rpartition(")")
            if name == "vdr" and rest.split()[0] != "Z":
                found.append(int(folder.name))
    return found


def wait(condition, what):
    end = time.monotonic() + LIMIT
    while not condition():
        if time.monotonic() > end:
            raise RuntimeError(f"waited {LIMIT} s for {what}")
        time.sleep(0.05)


def start():
    if running():
        raise RuntimeError("VDR runs already")
    before = LOG.stat().st_size if LOG.exists() else 0
    with PRINTED.open("wb") as printed:
        child = subprocess.Popen(
            VDR,
            stdin=subprocess.DEVNULL,
            stdout=printed,
            stderr=printed,
            start_new_session=True,
        )

    def said():
        return LOG.read_bytes()[before:] if LOG.exists() else b""

    wait(lambda: child.poll() is not None or LISTENS in said(), "VDR to start")
    if child.poll() is not None:
        lines = (said() + PRINTED.read_bytes()).decode(errors="replace").splitlines()
        errors = [line for line in lines if "ERROR" in line or line.startswith("vdr:")]
        raise RuntimeError(f"VDR ended with code {child.returncode}: " + " | ".join(errors[-5:]))


def stop():
    for process in running():
        with contextlib.suppress(ProcessLookupError):
            os.kill(process, signal.SIGTERM)
    wait(lambda: not running(), "VDR to end")


def serve():
    # VDR writes to the log of the system only. -s 0: never begin a new file.
    subprocess.run(["busybox", "syslogd", "-s", "0", "-O", str(LOG)], check=True)
    try:
        wait(Path("/dev/log").exists, "the log")
        start()
    except Exception as error:
        print("failed:", " ".join(str(error).split()), flush=True)
        return
    print("ready", flush=True)
    sys.stdin.buffer.read()


def in_container():
    return Path("/.dockerenv").exists()


def main(action, *words):
    if not in_container():
        sys.exit("vdr.py belongs in a container")  # `stop` ends every VDR it can see
    if action == "ask":
        try:
            sys.stdout.buffer.write(b"".join(line + b"\n" for line in ask(*words)))
        except Refused as error:
            sys.exit(str(error))
        except OSError as error:
            sys.exit(f"VDR does not answer: {error}")
        return
    try:
        {"serve": serve, "start": start, "stop": stop}[action]()
    except RuntimeError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main(*sys.argv[1:])
