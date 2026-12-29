# SPDX-License-Identifier: GPL-2.0-or-later
"""The serial console through a real port or a socket; both ends are on this computer."""

import os
import pty
import socket
import threading
import tty

import pytest

pytest.importorskip("serial")

from dvb_testfarm.modules.console import Console
from dvb_testfarm.modules.console_serial import SerialLine
from dvb_testfarm.outcome import NoResult


@pytest.fixture
def port():
    """Return the end of the receiver, and the name of the port."""
    receiver, computer = pty.openpty()
    tty.setraw(computer)
    yield receiver, os.ttyname(computer)
    os.close(receiver)
    os.close(computer)


@pytest.fixture
def server():
    with socket.create_server(("127.0.0.1", 0)) as listening:
        yield listening, f"socket://127.0.0.1:{listening.getsockname()[1]}"


def talk(line, say, hear):
    console = Console(line)
    say(b"loader 1.0\r\n")
    assert console.wait_for(r"loader (\S+)", timeout=5)[1] == "1.0"
    console.send("help\n")
    assert hear() == b"help\n"
    say(b"x" * 1000 + b"\nready\n")
    console.wait_for("ready", timeout=5)
    assert "x" * 1000 in console.text


def test_a_port(port):
    receiver, name = port
    line = SerialLine(name)
    line.open()
    assert line.receive() == b""  # it does not wait
    talk(line, lambda data: os.write(receiver, data), lambda: os.read(receiver, 100))
    line.close()


def test_over_the_network(server):
    listening, address = server
    line = SerialLine(address)
    line.open()
    other, _ = listening.accept()
    with other:
        talk(line, other.sendall, lambda: other.recv(100))
    with pytest.raises(NoResult, match="cannot be reached") as error:
        line.receive()
    assert "127.0.0.1" not in str(error.value.detail)
    line.close()


class Echo:
    """The other end of rfc2217://, with a port that says whatever it hears."""

    def __init__(self, connection):
        from serial import rfc2217, serial_for_url

        self.connection = connection
        self.port = serial_for_url("loop://", timeout=0)
        self.manager = rfc2217.PortManager(self.port, self)

    def write(self, data):
        self.connection.sendall(data)

    def run(self):
        while data := self.connection.recv(1000):
            self.port.write(b"".join(self.manager.filter(data)))
            self.write(b"".join(self.manager.escape(self.port.read(self.port.in_waiting))))


@pytest.mark.filterwarnings("ignore::DeprecationWarning")  # in pyserial itself
def test_a_port_of_another_computer(server):
    listening, address = server
    speeds = []

    def serve():
        connection, _ = listening.accept()
        with connection:
            echo = Echo(connection)
            echo.run()
            speeds.append(echo.port.baudrate)

    other = threading.Thread(target=serve, daemon=True)
    other.start()
    line = SerialLine(address.replace("socket", "rfc2217"), speed=57600)
    line.open()
    console = Console(line)
    console.send("x" * 1000 + "\nboot\n")
    assert console.wait_for("x{1000}\nboot\n", timeout=5)
    line.close()
    other.join(timeout=5)
    assert speeds == [57600]


def test_what_came_before_the_line_broke_is_kept(server):
    listening, address = server
    line = SerialLine(address)
    line.open()
    other, _ = listening.accept()
    other.sendall(b"the last words")
    other.close()
    assert Console(line).wait_for("the last words", timeout=5)
    line.close()


def test_nobody_answers(server):
    listening, address = server
    listening.close()
    with pytest.raises(NoResult, match="cannot be reached") as error:
        SerialLine(address).open()
    assert "127.0.0.1" not in str(error.value.detail)


def test_open_again_and_not_open(port):
    _, name = port
    line = SerialLine(name)
    with pytest.raises(NoResult, match="not open"):
        line.receive()
    for _ in range(2):  # every test opens and closes it
        line.open()
        assert line.receive() == b""
        line.close()
    line.close()


@pytest.mark.parametrize(
    "address", ["", "loop://", "spy:///dev/ttyS0", "rfc2217://host", "rfc2217://me@host:1"]
)
def test_an_address_that_is_wrong(address):
    with pytest.raises(ValueError, match="the address must be"):
        SerialLine(address)
