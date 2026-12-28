# SPDX-License-Identifier: GPL-2.0-or-later
"""The imitated CEC driver, without enigma2. test_real_enigma2.py has the real one."""

import json
import os
import socket
import threading
import tty

import pytest

from dvb_testfarm.modules import cec_pc_inside
from dvb_testfarm.modules.cec_pc import PcObserver
from dvb_testfarm.outcome import NoResult
from dvb_testfarm.places.base import Result
from dvb_testfarm.wait import wait_until


@pytest.fixture
def driver(tmp_path, monkeypatch):
    """The program runs; return the file that enigma2 would open."""
    monkeypatch.chdir(tmp_path)  # the name of a socket cannot be long
    monkeypatch.setattr(cec_pc_inside, "LINE", tmp_path / "line")
    monkeypatch.setattr(cec_pc_inside, "CONTROL", "control")
    behind, line = os.openpty()
    tty.setraw(line)
    control = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    control.bind("control")
    threading.Thread(target=cec_pc_inside.serve, args=(behind, control), daemon=True).start()
    return line


def seen(tmp_path, count):
    path = tmp_path / "line"

    def complete():
        lines = path.read_text().splitlines() if path.exists() else []
        return lines if len(lines) >= count else None

    return [json.loads(line)[1] for line in wait_until(complete, 10, "the messages", 0.02)]


def test_what_enigma2_writes(driver, tmp_path):
    # Two and a half messages at once, and then the rest.
    os.write(driver, bytes.fromhex("0001 36 0f03 821000 05"))
    os.write(driver, bytes.fromhex("02 446c"))

    assert seen(tmp_path, 3) == ["3036", "3f821000", "35446c"]


def test_what_enigma2_reads(driver):
    cec_pc_inside.send("048f")  # for another device: a driver does not pass it on
    cec_pc_inside.send("0f861000")
    cec_pc_inside.send("038f")

    received = b""
    while len(received) < 8:
        received += os.read(driver, 8 - len(received))
    assert received == bytes.fromhex("0003 861000 0001 8f")


class Device:
    def __init__(self, line=b"", code=0):
        self.line, self.code, self.commands, self.files = line, code, [], {}

    def read(self, path):
        return self.line

    def write(self, path, data):
        self.files[path] = data

    def run(self, command, timeout):
        self.commands.append(command[2:])
        return Result(self.code, "", "waited too long for enigma2")


def test_every_message_is_read_once():
    device = Device(b'[1.5, "3036"]\n[2.5, "3f8')
    observer = PcObserver(device)

    assert observer.receive() == [(1.5, b"\x30\x36")]
    device.line += b'21000"]\n'
    assert observer.receive() == [(2.5, b"\x3f\x82\x10\x00")]
    assert observer.receive() == []


def test_open_and_send():
    device = Device()
    observer = PcObserver(device)

    observer.open()
    observer.send(b"\x0f\x36")

    assert b"def serve" in device.files["/tmp/cec_pc_inside.py"]
    assert device.commands == [["start"], ["send", "0f36"]]


def test_a_driver_that_does_not_start_is_no_result():
    with pytest.raises(NoResult, match="waited too long for enigma2"):
        PcObserver(Device(code=1)).open()
