# SPDX-License-Identifier: GPL-2.0-or-later
"""The serial console through a port of this computer or over the network: docs/multiboot.md.

@pytest.fixture(scope="session")
def console_line():
    return SerialLine("rfc2217://serial.example.com:4001")

It needs pyserial: pip install pyserial.
"""

import re
import time

from ..outcome import NoResult, Reason
from .console import Line

ADDRESS = re.compile(r"/dev/\S+|COM\d+|(?:rfc2217|socket)://[^/?#@\s]+:\d+")
CHUNK = 65536
BUSY = 1  # seconds; a receiver that never stops talking gets no more at a time


class SerialLine(Line):
    """A line with 8 data bits, no parity and 1 stop bit, and no flow control.

    address  /dev/serial/by-id/..., COM3, rfc2217://host:port or socket://host:port
    speed    in bits per second. With socket:// the other side decides, and this does nothing.
    """

    def __init__(self, address, speed=115200):
        if not ADDRESS.fullmatch(address):
            raise ValueError(
                "the address must be a port, rfc2217://host:port or socket://host:port"
            )
        self._address, self._speed = address, speed
        self._port = None

    def __repr__(self):
        return "<SerialLine>"

    def open(self):
        try:
            import serial
        except ImportError:
            raise RuntimeError("the serial console needs pyserial: pip install pyserial") from None
        self.close()
        # pyserial refuses a limit for writing over the network.
        limit = {} if "://" in self._address else {"write_timeout": 10}
        # ser2net gives no answer about the lines for a modem when a port has none.
        more = "?ign_set_control" if self._address.startswith("rfc2217:") else ""
        try:
            self._port = serial.serial_for_url(
                self._address + more, baudrate=self._speed, timeout=0, **limit
            )
        except (OSError, ValueError) as error:
            raise unreachable(error) from None

    def receive(self):
        data, end = b"", time.monotonic() + BUSY
        try:
            # One look can give a single byte.
            while (more := self._opened().read(CHUNK)) and time.monotonic() < end:
                data += more
            return data + more
        except OSError as error:
            if data:  # the next look says that it is gone
                return data
            raise unreachable(error) from None

    def send(self, data):
        try:
            self._opened().write(data)
        except OSError as error:
            raise unreachable(error) from None

    def close(self):
        port, self._port = self._port, None
        if port:
            port.close()

    def _opened(self):
        if self._port is None:
            raise NoResult(Reason.CONNECTION, "the serial console is not open")
        return self._port


def unreachable(error):
    # Not the text of the error: it can hold the address.
    why = type(error).__name__
    return NoResult(Reason.CONNECTION, f"the serial console cannot be reached ({why})")
