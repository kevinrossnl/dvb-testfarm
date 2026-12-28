# SPDX-License-Identifier: GPL-2.0-or-later
"""Run Python inside enigma2 on a receiver, through a small plugin of our own.

The plugin is only there during a test that asks for it. enigma2 loads plugins when
it starts, so it is started again for it, and once more when the plugin is gone.

It listens on a socket in its own folder, which only root can open: not on the
network. A request is Python; the answer is JSON. The code runs in the main loop,
like all Python in enigma2, so nothing else happens until it is done.
"""

import base64
import json

from ..systems.base import ProgramGone

NAME = "DvbTestfarm"
FOLDER = f"/usr/lib/enigma2/python/Plugins/Extensions/{NAME}"
SOCKET = f"{FOLDER}/socket"
START_LIMIT = 120

# For every Python that enigma2 has ever had: 2.7 and later.
PLUGIN = '''\
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs Python for a test of dvb-testfarm. It is removed after that test."""

import json
import os
import socket
import struct
import traceback

from Plugins.Plugin import PluginDescriptor
from twisted.internet import reactor

SOCKET = os.path.join(os.path.dirname(os.path.abspath(__file__)), "socket")


def receive(connection, size):
    parts = b""
    while len(parts) < size:
        part = connection.recv(min(65536, size - len(parts)))
        if not part:
            raise EOFError("the request ended too soon")
        parts += part
    return parts


def answer(source, session):
    names = {"__name__": "dvb_testfarm", "session": session, "result": None}
    try:
        exec(compile(source, "<test>", "exec"), names)
        return json.dumps({"result": names["result"], "pid": os.getpid()})
    except BaseException:  # SystemExit too: it must not stop enigma2 by accident
        return json.dumps({"error": traceback.format_exc(), "pid": os.getpid()})


class Listener(object):
    """For the main loop of enigma2: it calls `doRead` when somebody connects."""

    def __init__(self, session):
        self.session = session
        if os.path.exists(SOCKET):  # of an enigma2 that crashed
            os.unlink(SOCKET)
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.bind(SOCKET)
        os.chmod(SOCKET, 0o600)
        self.socket.listen(5)

    def fileno(self):
        return self.socket.fileno()

    def logPrefix(self):
        return "dvb-testfarm"

    def connectionLost(self, reason):
        self.socket.close()

    def doRead(self):
        connection = self.socket.accept()[0]
        try:
            connection.settimeout(10)
            size = struct.unpack("!I", receive(connection, 4))[0]
            source = receive(connection, size)
            connection.sendall(answer(source, self.session).encode("utf-8"))
        except Exception:
            traceback.print_exc()
        finally:
            connection.close()


def start(reason, session=None, **kwargs):
    if reason == 0 and session:
        reactor.addReader(Listener(session))


def Plugins(**kwargs):
    return PluginDescriptor(
        name="dvb-testfarm", where=PluginDescriptor.WHERE_SESSIONSTART, fnc=start
    )
'''

# Exit codes: 3 nothing listens, 4 enigma2 went away without an answer.
CLIENT = """\
import base64, os, socket, struct, sys, time
source = base64.b64decode("@SOURCE@")
end = time.time() + @WAIT@
while True:
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.connect("@SOCKET@")
        break
    except (OSError, socket.error):
        connection.close()
        if time.time() >= end:
            sys.exit(3)
        time.sleep(0.2)
parts = []
try:
    connection.sendall(struct.pack("!I", len(source)) + source)
    while True:
        part = connection.recv(65536)
        if not part:
            break
        parts.append(part)
except (OSError, socket.error):
    pass
if not parts:
    sys.exit(4)
os.write(1, base64.b64encode(b"".join(parts)))
"""

ASK = """\
python=$(command -v python3 || command -v python) || exit 5
"$python" - <<'END_OF_CLIENT'
@CLIENT@END_OF_CLIENT
"""


class NotRunning(ProgramGone):
    """Nothing listens: enigma2 has not started, or not with the helper."""


class Gone(ProgramGone):
    """enigma2 ended while it ran the code."""


def files():
    """Return what to install, for `Undo.install`."""
    return {
        f"{FOLDER}/__init__.py": (b"", 0o600),
        f"{FOLDER}/plugin.py": (PLUGIN.encode(), 0o600),
    }


def ask(ssh, source, timeout, wait=START_LIMIT):
    """Run Python inside enigma2. Return {"result": ...} or {"error": ...}, and the pid."""
    client = (
        CLIENT.replace("@SOURCE@", base64.b64encode(source.encode()).decode())
        .replace("@WAIT@", str(wait))
        .replace("@SOCKET@", SOCKET)
    )
    answer = ssh.call(ASK.replace("@CLIENT@", client), timeout + wait)
    if answer.code == 3:
        raise NotRunning(f"enigma2 did not start with the helper within {wait:g} s")
    if answer.code == 4:
        raise Gone("enigma2 ended while it ran the code")
    if answer.code:
        raise RuntimeError(
            f"the helper cannot be asked: {answer.stderr.decode(errors='replace').strip()[-300:]}"
        )
    return json.loads(base64.b64decode(answer.stdout))
