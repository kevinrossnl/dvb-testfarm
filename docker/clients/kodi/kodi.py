# SPDX-License-Identifier: GPL-2.0-or-later
"""Starts and asks Kodi, inside its container. It is a client of the TVHeadend beside it.

Usage: kodi.py serve     the main process: starts Kodi, says `ready` or `failed: why`, and ends
                         when its input is closed, and the container with it
       kodi.py ask       read [method, parameters] as JSON, ask Kodi, and print the answer
       kodi.py screen    print a number that belongs to the picture that is on the screen now
"""

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

PORT = 9090
HOME = Path("/tmp/kodi")
DATA = HOME / ".kodi/userdata"
SCREENS = Path("/tmp/screens")
LOG = Path("/tmp/kodi.out")
LIMIT = 60
CLIENT = "pvr.hts"
QUESTION = 10100  # the window with "yes" and "no"
SETTINGS = """<settings version="2">
<setting id="services.esenabled">true</setting>
<setting id="general.addonupdates">2</setting>
<setting id="pvrmanager.startgroupchannelnumbersfromone">false</setting>
</settings>
"""
SERVER = """<settings version="2">
<setting id="kodi_addon_instance_name">TVHeadend</setting>
<setting id="kodi_addon_instance_enabled">true</setting>
<setting id="host">127.0.0.1</setting>
<setting id="http_port">9981</setting>
<setting id="htsp_port">9982</setting>
</settings>
"""


class Refused(Exception):
    """Kodi answers that it will not do this."""


def call(method, parameters):
    """Ask Kodi something and return the answer. What it tells in between is left out."""
    question = {"jsonrpc": "2.0", "id": 1, "method": method, "params": parameters}
    with socket.create_connection(("127.0.0.1", PORT), 10) as connection:
        connection.settimeout(LIMIT)
        connection.sendall(json.dumps(question).encode())
        waiting, decoder = b"", json.JSONDecoder()
        while part := connection.recv(65536):
            waiting += part
            while waiting:
                try:
                    said, end = decoder.raw_decode(waiting.decode())
                except ValueError:  # it is not all there yet
                    break
                waiting = waiting.decode()[end:].lstrip().encode()
                if said.get("id") != 1:
                    continue
                if "error" in said:
                    raise Refused(f"{method}: {said['error']['message']}")
                return said["result"]
    raise ConnectionError("Kodi ended the connection")


def answers():
    try:
        return call("JSONRPC.Ping", {}) == "pong"
    except OSError:
        return False


def wait(condition, what):
    end = time.monotonic() + LIMIT
    while not condition():
        if time.monotonic() > end:
            raise RuntimeError(f"waited {LIMIT} s for {what}")
        time.sleep(0.1)


def start():
    (DATA / "addon_data" / CLIENT).mkdir(parents=True)
    (DATA / "guisettings.xml").write_text(SETTINGS)
    (DATA / "addon_data" / CLIENT / "instance-settings-1.xml").write_text(SERVER)
    # Sound that goes nowhere. Without any device Kodi waits for one, and does not play.
    (HOME / ".asoundrc").write_text("pcm.!default { type null }\nctl.!default { type null }\n")
    SCREENS.mkdir()
    with LOG.open("ab") as log:
        words = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log}
        screen = subprocess.Popen(
            [*("Xvfb", ":7", "-screen", "0", "1280x720x24"), "-nolisten", "tcp", "-fbdir", SCREENS],
            **words,
        )
        wait(lambda: screen.poll() is not None or Path("/tmp/.X11-unix/X7").exists(), "a screen")
        kodi = subprocess.Popen(
            ["kodi", "--standalone", "--windowing=x11", "--audio-backend=alsa"],
            env={**os.environ, "DISPLAY": ":7", "LIBGL_ALWAYS_SOFTWARE": "1"},
            **words,
        )
    wait(lambda: kodi.poll() is not None or answers(), "Kodi to start")
    if kodi.poll() is not None:
        lines = LOG.read_text(errors="replace").splitlines()[-5:]
        raise RuntimeError(f"Kodi ended with code {kodi.returncode}: " + " | ".join(lines))
    # An addon that comes with the system is off until somebody turns it on.
    call("Addons.SetAddonEnabled", {"addonid": CLIENT, "enabled": True})
    close_question()


def close_question():
    """Kodi also asks on the screen whether to turn the addon on. That would hide the picture."""
    end = time.monotonic() + 10
    while time.monotonic() < end:
        shown = call("GUI.GetProperties", {"properties": ["currentwindow"]})["currentwindow"]
        if shown["id"] == QUESTION:
            call("Input.Back", {})
            return
        time.sleep(0.2)


def serve():
    try:
        start()
    except Exception as error:
        print("failed:", " ".join(str(error).split()), flush=True)
        return
    print("ready", flush=True)
    sys.stdin.buffer.read()


def ask():
    json.dump(call(*json.load(sys.stdin)), sys.stdout)


def screen():
    print(hashlib.sha256((SCREENS / "Xvfb_screen0").read_bytes()).hexdigest())


def in_container():
    return Path("/.dockerenv").exists()


def main(action):
    if not in_container():
        sys.exit("kodi.py belongs in a container")
    try:
        {"serve": serve, "ask": ask, "screen": screen}[action]()
    except (Refused, RuntimeError) as error:
        sys.exit(str(error))
    except OSError as error:
        sys.exit(f"Kodi does not answer: {error}")


if __name__ == "__main__":
    main(*sys.argv[1:])
