# SPDX-License-Identifier: GPL-2.0-or-later
"""Stands in for Neutrino, and for the script that starts it, on a receiver in a directory.

    fake_neutrino.py start ROOT     be /etc/init.d/start_neutrino
    fake_neutrino.py run ROOT       be neutrino, until it is stopped

It does what the real ones do and a round depends on: the script looks at the exit code, and
restarts the program, restarts the receiver or switches it off. The program answers on its web
interface, reads its lists only when it starts, and writes its settings only when it stops.
"""

import contextlib
import os
import re
import signal
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ElementTree
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CONFIG = "var/tuxbox/config"
SHUTDOWN, REBOOT, RESTART = 1, 2, 3
NOTES = "neutrino-notes"  # next to the root: what happened


def note(root, text):
    with (root.parent / NOTES).open("a") as file:
        file.write(f"{text}\n")


def asked(root, name):
    """Tell whether the test asks for a fault."""
    return (root.parent / name).exists()


def appear(root, name, parent, *command):
    """Be in /proc, as the kernel does it."""
    folder = root / f"proc/{os.getpid()}"
    folder.mkdir()
    began = 400_000 + os.getpid() % 10_000
    text = f"{os.getpid()} ({name}) S {parent} 1 1 0 -1 " + "0 " * 13 + f"{began} 0 0\n"
    (folder / "stat").write_text(text)
    (folder / "cmdline").write_bytes(b"".join(f"{word}\0".encode() for word in command))
    (folder / "comm").write_text(f"{name}\n")
    return folder


def forget(folder):
    with contextlib.suppress(FileNotFoundError):
        for name in ("comm", "cmdline", "stat"):
            (folder / name).unlink()
        folder.rmdir()


def alive(process):
    try:
        return ") Z " not in Path(f"/proc/{process}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return False


def start(root):
    folder = appear(root, "start_neutrino", 1, "/bin/sh", "/etc/init.d/start_neutrino")
    while True:
        child = subprocess.Popen(
            [sys.executable, "-S", __file__, "run", str(root)], stdin=subprocess.DEVNULL
        )
        code = child.wait()
        forget(root / f"proc/{child.pid}")
        if code != RESTART:
            break
        note(root, "the script starts it again")
    note(root, {SHUTDOWN: "poweroff", REBOOT: "reboot", 0: "end"}.get(code, "crash, so reboot"))
    forget(folder)


def leave_a_zombie(root, folder):
    """Until its parent asks how it ended, or is gone, the kernel still knows the name."""
    parent, stat = os.getppid(), folder / "stat"
    stat.write_text(stat.read_text().replace(") S ", ") Z "))
    if os.fork():
        return
    while folder.exists() and alive(parent):
        time.sleep(0.02)
    if folder.exists():  # `init` cleans up
        forget(folder)
        forget(root / f"proc/{parent}")
    os._exit(0)


class Neutrino:
    def __init__(self, root):
        self.root, self.config = root, root / CONFIG
        self.code, self.ending = 0, threading.Event()
        self.settings = self.read("neutrino.conf")
        self.settings["starts"] = str(int(self.settings["starts"]) + 1)
        self.asleep = False
        source = (self.config / "satellites.xml").read_bytes()
        self.names = {
            each.get("position"): each.get("name")
            for each in ElementTree.fromstring(source).iter("sat")
        }
        self.dish = self.read("zapit/frontend.conf")
        self.services = (self.config / "zapit/services.xml").read_text()

    def read(self, name):
        lines = (self.config / name).read_text().splitlines()
        return dict(line.split("=", 1) for line in lines if "=" in line)

    def write(self, name, values):
        text = "".join(f"{name}={value}\n" for name, value in sorted(values.items()))
        (self.config / name).write_text(text)

    def save(self):
        self.write("neutrino.conf", self.settings)
        # A satellite that is not in the list it started with is forgotten.
        place = re.compile(r"fe\d_position_(-?\d+)")
        self.write(
            "zapit/frontend.conf",
            {
                name: value
                for name, value in self.dish.items()
                if not (found := place.fullmatch(name)) or found[1] in self.names
            },
        )

        def renamed(found):
            name = self.names.get(found[2], found[1])
            return f'<sat name="{name}" position="{found[2]}"'

        text = re.sub(r'<sat name="([^"]*)" position="([^"]*)"', renamed, self.services)
        (self.config / "zapit/services.xml").write_text(text)

    def control(self, command, word):
        """Return the status and the answer."""
        note(self.root, f"{command} {word}".strip())
        if asked(self.root, "wants a password"):
            return 401, "Unauthorized\n"
        if command == "standby" and word in ("on", "off"):
            self.asleep = word == "on"
            return 200, "ok\n"
        if command == "standby" and not word:
            return 200, "on\n" if self.asleep else "off\n"
        if command == "restart" and not word:
            if not asked(self.root, "a question on the screen"):
                self.code = RESTART
                self.ending.set()
            return 200, "ok\n"
        return 404, "no such command\n"

    def serve(self):
        neutrino = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                path, _, word = self.path.partition("?")
                status, text = neutrino.control(path.removeprefix("/control/"), word)
                self.send_response(status)
                self.send_header("Content-Length", str(len(text)))
                self.end_headers()
                self.wfile.write(text.encode())

            def log_message(self, *arguments):
                pass

        port = int(self.read("nhttpd.conf")["WebsiteMain.port"])
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        return server


def run(root):
    neutrino = Neutrino(root)
    folder = appear(root, "neutrino", os.getppid(), "neutrino")
    signal.signal(signal.SIGTERM, lambda *_: os._exit(-1 % 256))
    if asked(root, "late"):
        time.sleep(1)
    server = neutrino.serve()
    note(root, "started")
    neutrino.ending.wait()
    time.sleep(0.2)  # the answer goes out first
    server.shutdown()
    server.server_close()
    neutrino.save()
    leave_a_zombie(root, folder)
    os._exit(neutrino.code)


if __name__ == "__main__":
    {"start": start, "run": run}[sys.argv[1]](Path(sys.argv[2]))
