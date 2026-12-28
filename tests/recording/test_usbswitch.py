# SPDX-License-Identifier: GPL-2.0-or-later
"""The disk goes away only when that is allowed, and always comes back."""

import errno
import json
import signal
import subprocess

import pytest

from dvb_testfarm.modules import usbswitch
from dvb_testfarm.modules.usbswitch import PretendUsbSwitch, Usb, UsbRefused, UsbSwitch
from dvb_testfarm.places.base import Result


class Recorder(UsbSwitch):
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def switch(self, on):
        self.calls.append(on)
        if self.fail:
            raise OSError("no answer")


def test_refused_while_something_is_written():
    switch, busy = Recorder(), ["sda1 is written to"]
    usb = Usb(switch, writing=lambda: busy)

    with pytest.raises(UsbRefused, match="sda1 is written to; say while_writing=True"):
        usb.off()
    assert switch.calls == []

    usb.off(while_writing=True)
    usb.on()
    busy.clear()
    usb.off()
    assert switch.calls == [False, True, False]


def test_forbidden():
    def refuse():
        raise PermissionError

    switch = Recorder()
    with pytest.raises(PermissionError):
        Usb(switch, allowed=refuse).off()
    assert switch.calls == []


def test_a_switch_that_does_not_confirm_counts_as_disconnected():
    """So that the fixture tries to connect the disk after the test."""
    usb = Usb(Recorder(fail=True))
    with pytest.raises(OSError, match="no answer"):
        usb.off()
    assert not usb.connected


CONFTEST = """
import pytest
from dvb_testfarm.modules.usbswitch import UsbSwitch

pytest_plugins = ["dvb_testfarm.modules.usbswitch"]

class Switch(UsbSwitch):
    def open(self): note("open")
    def switch(self, on): note("on" if on else "off")
    def close(self): note("close")

def note(text):
    with open("switch.txt", "a") as file:
        file.write(text + "\\n")

@pytest.fixture
def usb_switch():
    return Switch()
"""


@pytest.fixture
def run(receivers, device, pytester):
    def run(mark, conftest=CONFTEST, body="usb.off(while_writing=True)\n    assert 0"):
        found = {"tv": device("192.0.2.10", impact="disruptive")}
        (pytester.path / "devices.yaml").write_text(json.dumps({"devices": found}))
        pytester.makeconftest(conftest)
        pytester.makepyfile(
            f"""
import pytest

@pytest.mark.dut({mark})
def test_it(dut, usb):
    {body}
"""
        )
        result = pytester.runpytest_subprocess("--dut-impact=disruptive", "-rs")
        path = pytester.path / "switch.txt"
        return result, path.read_text().split() if path.exists() else []

    return run


def test_on_a_receiver_the_test_must_be_disruptive(run):
    result, calls = run("'receiver', impact='safe'")

    result.stdout.fnmatch_lines(["*must be disruptive*"])
    assert calls == []


def test_without_a_switch_the_test_is_skipped(run):
    result, _ = run(
        "'receiver', impact='safe'",
        conftest='pytest_plugins = ["dvb_testfarm.modules.usbswitch"]',
    )

    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*no usb switch is connected*"])


def test_the_disk_comes_back_after_a_failure(pytester):
    """At a place without a receiver, so that no impact stands in the way."""
    pytester.makeconftest(
        CONFTEST
        + """
class Dut:
    receiver = False
    def check_allowed(self, action): note(action)

@pytest.fixture
def dut():
    return Dut()
"""
    )
    pytester.makepyfile("def test_it(usb):\n    usb.off()\n    assert 0\n")

    pytester.runpytest_subprocess().assert_outcomes(failed=1)

    assert (pytester.path / "switch.txt").read_text().split() == [
        *("open", "usb-switch", "off", "on", "close")
    ]


# The library for the pc

USE = """
import ctypes, json, mmap, os

folder = os.environ["FOLDER"]
libc = ctypes.CDLL(None, use_errno=True)

def error_of(call):
    try:
        call()
    except OSError as error:
        return error.errno
    return 0

def fopen(path):
    libc.fopen.restype = ctypes.c_void_p
    file = ctypes.c_void_p(libc.fopen(path.encode(), b"wb"))
    libc.fputs(b"text", file)
    return libc.fclose(file)

file = os.open(folder + "/file", os.O_RDWR | os.O_CREAT)
found = [
    error_of(lambda: os.write(file, b"x")),
    error_of(lambda: os.pwrite(file, b"x", 0)),
    error_of(lambda: os.pread(file, 1, 0)),
    error_of(lambda: os.fsync(file)),
    fopen(folder + "/other"),
]
print(json.dumps(found), flush=True)
os.ftruncate(file, 4096)
page = mmap.mmap(file, 4096, prot=mmap.PROT_READ)
print(page[0])
"""


class Local:
    """A device that is this computer, for PretendUsbSwitch."""

    def run(self, command):
        done = subprocess.run(command, capture_output=True, text=True)
        return Result(done.returncode, done.stdout, done.stderr)


@pytest.fixture
def disk(tmp_path, monkeypatch, library):
    """Return the folder that can fail, the switch, and a function that uses a folder."""
    state, folder = tmp_path / "state", tmp_path / "disk"
    state.write_bytes(bytes(usbswitch.SIZE))
    monkeypatch.setattr(usbswitch, "STATE", str(state))
    folder.mkdir()
    (tmp_path / "disk2").mkdir()
    run = library("unreliable-storage/storage.c", state)

    def use(folder):
        monkeypatch.setenv("FOLDER", str(folder))
        done = run(USE)
        first, *rest = done.stdout.splitlines()
        return json.loads(first), rest, done.returncode

    return folder, PretendUsbSwitch(Local(), str(folder)), use


def test_library(disk):
    folder, switch, use = disk
    fine = [0, 0, 0, 0, 0], ["120"], 0
    assert use(folder) == fine

    switch.switch(False)
    codes, rest, code = use(folder)
    assert codes == [errno.EIO] * 4 + [-1]
    assert (rest, code) == ([], -signal.SIGBUS)  # as the kernel does for a real disk
    # Names are still known, and another folder with a name that begins the same is fine.
    assert {path.name for path in folder.iterdir()} == {"file", "other"}
    assert use(folder.with_name("disk2")) == fine

    switch.switch(True)
    assert use(folder) == fine


ASYNCHRONOUS = """
import ctypes, os, time

libc = ctypes.CDLL(None, use_errno=True)
file = os.open(os.environ["FOLDER"] + "/file", os.O_RDWR | os.O_CREAT)

class Request(ctypes.Structure):  # struct aiocb of glibc for 64 bits
    _fields_ = [("file", ctypes.c_int), ("code", ctypes.c_int), ("priority", ctypes.c_int),
                ("buffer", ctypes.c_char_p), ("size", ctypes.c_size_t),
                ("rest", ctypes.c_char * 200)]

request = Request(file=file, buffer=b"text", size=4)
assert libc.aio_write(ctypes.byref(request)) == 0
while (error := libc.aio_error(ctypes.byref(request))) == 115:
    time.sleep(0.01)
print("[%d]" % error)
"""


def test_library_with_asynchronous_writing(disk, library, tmp_path, monkeypatch):
    folder, switch, _ = disk
    monkeypatch.setenv("FOLDER", str(folder))
    run = library("unreliable-storage/storage.c", tmp_path / "state")

    assert run(ASYNCHRONOUS).stdout == "[0]\n"
    assert (folder / "file").read_bytes() == b"text"
    switch.switch(False)
    assert run(ASYNCHRONOUS).stdout == f"[{errno.EIO}]\n"


def test_folder_must_be_a_full_path():
    with pytest.raises(ValueError, match="not the full path"):
        PretendUsbSwitch(Local(), "movie")
