# SPDX-License-Identifier: GPL-2.0-or-later
"""The pretended tuners without enigma2 and without Docker."""

import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from dvb_testfarm.wait import wait_until

FOLDER = Path(__file__).resolve().parents[2] / "docker/pc/pretend-tuner"

# What a program does with a tuner, in Python: open, ioctl, poll and read are the
# same calls as in enigma2.
CLIENT = """
import ctypes, json, os, select, struct, sys, time

libc = ctypes.CDLL(None, use_errno=True)
FE_SET_PROPERTY, FE_READ_STATUS, FE_GET_EVENT = 0x40106F52, 0x80046F45, 0x80286F4E
FE_SET_TONE, FE_SET_VOLTAGE = 0x6F42, 0x6F43
DMX_SET_FILTER, DMX_SET_SOURCE, DMX_STOP = 0x403C6F2B, 0x40046F31, 0x6F2A
DMX_SET_PES_FILTER, DMX_ADD_PID = 0x40146F2C, 0x40026F33
V, H, ON, OFF = 0, 1, 0, 1

def device(name):
    return os.open("/dev/dvb/adapter0/" + name, os.O_RDWR | os.O_NONBLOCK)

def ioctl(fd, request, argument=0):
    if isinstance(argument, bytes):
        argument = ctypes.create_string_buffer(argument, len(argument))
    if libc.ioctl(fd, ctypes.c_ulong(request), argument) < 0:
        raise OSError(ctypes.get_errno(), hex(request))
    return argument.raw if hasattr(argument, "raw") else None

def tune(fd, system, frequency, symbol_rate=22000000, more=()):
    wanted = [(2, 0), (17, system), (3, frequency), (8, symbol_rate), *more, (1, 0)]
    data = b"".join(struct.pack("<I12xI52xi", *each, 0) for each in wanted)
    properties = ctypes.create_string_buffer(data, len(data))
    ioctl(fd, FE_SET_PROPERTY, struct.pack("<I4xQ", len(wanted), ctypes.addressof(properties)))

def event(fd, limit=5):
    if not select.select([fd], [], [], limit)[0]:
        return None
    return struct.unpack_from("<I", ioctl(fd, FE_GET_EVENT, bytes(40)))[0]

def status(fd):
    return struct.unpack("<I", ioctl(fd, FE_READ_STATUS, bytes(4)))[0]

def filtered(pid, value, mask, mode=b"", number=0):
    fd = device("demux0")
    ioctl(fd, DMX_SET_SOURCE, struct.pack("<I", number))
    ioctl(fd, DMX_SET_FILTER, struct.pack("<H16s16s16s2xII", pid, value, mask, mode, 0, 4))
    return fd

def read(fd, limit=5, size=4096):
    return os.read(fd, size) if select.select([fd], [], [], limit)[0] else None

result = None
"""


def load():
    """Import tuner.py, without leaving compiled files in the recipe."""
    spec = importlib.util.spec_from_file_location("pretend_tuner", FOLDER / "tuner.py")
    module = importlib.util.module_from_spec(spec)
    exec(compile(spec.loader.get_source("pretend_tuner"), spec.origin, "exec"), module.__dict__)
    return module


@pytest.fixture
def sections_in():
    return load().sections_in


class Tuners:
    def __init__(self, home, library):
        self.home, self.library = home, library

    def ask(self, **question):
        with socket.socket(socket.AF_UNIX) as control:
            control.connect(str(self.home / "control"))
            control.sendall(json.dumps(question).encode() + b"\n")
            with control.makefile() as talk:
                return json.loads(talk.read())

    def on_air(self, *broadcasts):
        listed = []
        for number, (data, rest) in enumerate(broadcasts):
            path = self.home / f"{number}.ts"
            path.write_bytes(data)
            listed.append({"file": str(path), **rest})
        return self.ask(on_air=listed)

    def start(self, source):
        return subprocess.Popen(
            [sys.executable, "-c", f"{CLIENT}\n{source}\nprint(json.dumps(result))"],
            env={**os.environ, "LD_PRELOAD": str(self.library)},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def run(self, source):
        """Run a program that uses the tuners; return what it puts in `result`."""
        output, errors = self.start(source).communicate(timeout=60)
        assert not errors, errors
        return json.loads(output.splitlines()[-1])


@pytest.fixture
def tuners(tmp_path_factory):
    if sys.platform != "linux" or not shutil.which("gcc"):
        pytest.skip("needs Linux and gcc")
    if not Path("/usr/include/linux/dvb/frontend.h").exists():
        pytest.skip("needs the headers of the kernel")
    home = tmp_path_factory.mktemp("t")
    library = home / "tuner.so"
    subprocess.run(
        ["gcc", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC"]
        + [f'-DSOCKET="{home}/socket"', "-o", library, FOLDER / "tuner.c"],
        check=True,
    )
    serve = (
        "import sys, pathlib; sys.path.insert(0, sys.argv[1]); import tuner;"
        " tuner.HERE = pathlib.Path(sys.argv[2]); print('ready', flush=True);"
        " tuner.Farm().serve()"
    )
    server = subprocess.Popen(
        [sys.executable, "-B", "-c", serve, FOLDER, home], stdout=subprocess.PIPE
    )
    try:
        server.stdout.readline()
        wait_until(
            lambda: server.poll() is not None or (home / "control").exists(),
            20,
            "the pretended tuners",
            interval=0.01,
        )
        assert server.poll() is None
        yield Tuners(home, library)
        assert server.poll() is None, "it stopped"
    finally:
        server.kill()
        server.communicate()
