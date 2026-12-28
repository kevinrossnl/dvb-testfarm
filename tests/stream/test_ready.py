# SPDX-License-Identifier: GPL-2.0-or-later
"""The start scripts wait for the file of a socket. Once it is there, the program must listen."""

import socket
import subprocess
import sys
from pathlib import Path

import pytest

from dvb_testfarm.wait import wait_until

DOCKER = Path(__file__).resolve().parents[2] / "docker"

# On a busy computer this pause comes by itself.
SLOW = """
import pathlib, runpy, socket, sys, time

class Slow(socket.socket):
    def listen(self, *arguments):
        time.sleep(0.5)
        super().listen(*arguments)

program = runpy.run_path(sys.argv[1])
serve = program["Farm"]().serve if "Farm" in program else program["serve"]
serve.__globals__["HERE"] = pathlib.Path(sys.argv[2])
socket.socket = Slow
serve()
"""


@pytest.mark.parametrize(
    ("program", "device"),
    [("pc/pretend-tuner/tuner.py", "socket"), ("services/satip-client/driver.py", "vtuner")],
)
def test_the_file_is_there_when_the_program_listens(tmp_path_factory, program, device):
    if not hasattr(socket, "SOCK_SEQPACKET"):
        pytest.skip("needs Linux")
    home = tmp_path_factory.mktemp("r")  # the name of a socket cannot be long
    server = subprocess.Popen([sys.executable, "-B", "-c", SLOW, DOCKER / program, home])
    clients = []  # a program can end when its only client goes away
    try:
        for name, kind in ((device, socket.SOCK_SEQPACKET), ("control", socket.SOCK_STREAM)):
            wait_until((home / name).exists, 20, name, interval=0.01)
            clients.append(socket.socket(socket.AF_UNIX, kind))
            clients[-1].connect(str(home / name))
        assert server.poll() is None
    finally:
        server.kill()
        server.wait()
        for client in clients:
            client.close()
