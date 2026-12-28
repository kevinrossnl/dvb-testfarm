# SPDX-License-Identifier: GPL-2.0-or-later
"""The CEC driver that a receiver has, imitated in the container of the pc.

    start      start enigma2 again, now with /dev/hdmi_cec
    send HEX   put a message on the line; the first byte holds both addresses

enigma2 opens, reads and writes that file itself, with its own code. Behind it is
a pseudo terminal instead of hardware. What enigma2 writes goes to LINE with the
time, as it came. This program answers nothing and leaves nothing out.

A message in this file is: address, length, bytes. When enigma2 writes, the
address is that of the receiver of the message; when it reads, of the sender.
"""

import json
import os
import select
import signal
import socket
import subprocess
import sys
import time
import tty
from pathlib import Path

HERE = Path("/opt/dvb-testfarm")
DEVICE = Path("/dev/hdmi_cec")
LINE = Path("/tmp/cec-line")
CONTROL = "/tmp/cec-control"
OWN = 3  # tuner 1: what enigma2 is as long as no driver says something else
EVERYONE = 15

START = """
/usr/bin/enigma2 >>/tmp/enigma2.log 2>&1 </dev/null
echo $? >/opt/dvb-testfarm/ended
"""


def find_enigma2():
    for path in Path("/proc").glob("[0-9]*/comm"):
        try:
            if path.read_text().strip() == "enigma2":
                return int(path.parent.name)
        except OSError:  # it ended in the meantime
            pass
    return None


def wait_for(condition, what):
    end = time.monotonic() + 20
    while not (answer := condition()):
        if time.monotonic() > end:
            sys.exit(f"waited too long for {what}")
        time.sleep(0.05)
    return answer


def ended():
    path = HERE / "ended"
    return path.exists() and path.read_text().strip()


def start():
    # enigma2 looks for the driver only when it starts, so it has to start again.
    process = wait_for(lambda: ended() or find_enigma2(), "enigma2")
    if not ended():
        os.kill(process, signal.SIGKILL)
        wait_for(ended, "the end of enigma2")
    (HERE / "ended").unlink()
    (HERE / "socket").unlink(missing_ok=True)

    driver, line = os.openpty()
    tty.setraw(line)
    DEVICE.symlink_to(os.ttyname(line))
    control = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    control.bind(CONTROL)
    LINE.touch()
    if os.fork() == 0:
        os.setsid()
        nothing = os.open(os.devnull, os.O_RDWR)
        for number in range(3):
            os.dup2(nothing, number)
        serve(driver, control)
    subprocess.Popen(
        ["bash", "-c", START],
        cwd="/root",
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def serve(driver, control):
    waiting = b""
    with LINE.open("a", buffering=1) as line:
        while True:
            ready, _, _ = select.select([driver, control], [], [])
            if driver in ready:
                waiting += os.read(driver, 4096)
                now = time.time()
                while len(waiting) > 1 and len(waiting) >= 2 + waiting[1]:
                    to, end = waiting[0], 2 + waiting[1]
                    frame = bytes([OWN << 4 | to & 15]) + waiting[2:end]
                    line.write(json.dumps([now, frame.hex()]) + "\n")
                    waiting = waiting[end:]
            if control in ready:
                frame = control.recv(64)
                # A driver passes on what is for this device or for everyone.
                if len(frame) > 1 and frame[0] & 15 in (OWN, EVERYONE):
                    os.write(driver, bytes([frame[0] >> 4, len(frame) - 1]) + frame[1:])


def send(frame):
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as control:
        control.sendto(bytes.fromhex(frame), CONTROL)


if __name__ == "__main__":
    {"start": start, "send": send}[sys.argv[1]](*sys.argv[2:])
