# SPDX-License-Identifier: GPL-2.0-or-later
"""The other side of the virtual tuner: the kernel, and enigma2 that changes channel.

    driver.py serve          wait for satip-client, and for a question
    driver.py ask            pass a question (JSON) from standard input; print the answer

A question: {"frequency": MHz, "asks_settings": bool, "seconds": limit, "pids": [...]}.
It tunes, and reads the status every 50 ms like the kernel does, until there is a
lock, the client says that time is up, or the limit is reached. The answer is

    {"end": "lock", "timed out" or "no answer yet", "after": seconds, "received": bytes}

With "listen": seconds it does not tune, but only counts what comes in.
"""

import json
import select
import socket
import struct
import sys
import time
from pathlib import Path

HERE = Path("/opt/dvb-testfarm")
SIZE = 80  # struct vtuner_message: the type, and a union
READ_STATUS, PIDLIST, SET_PROPERTY, GET_TUNE_SETTINGS = 3, 14, 16, 18
SET_TONE, SET_VOLTAGE = 8, 9
HAS_LOCK, TIMED_OUT = 0x10, 0x20
# From linux/dvb/frontend.h.
TUNE, CLEAR, FREQUENCY, MODULATION, SYMBOL_RATE, INNER_FEC, ROLLOFF, PILOT, DELIVERY = (
    1, 2, 3, 4, 8, 9, 13, 12, 17,
)  # fmt: skip
DVBS2, PSK_8, FEC_3_4 = 6, 9, 3


class Driver:
    def __init__(self, client):
        self.client = client
        self.received = 0

    def take(self, limit):
        """Handle one message of the client; return its response, if it is one."""
        if not select.select([self.client], [], [], max(0, limit))[0]:
            return None
        data = self.client.recv(256)
        if not data:
            raise RuntimeError("satip-client has ended")
        if data[:1] == b"D":
            self.received += struct.unpack("Q", data[1:])[0]
            return None
        return data[1:]

    def tell(self, kind, body=b"", answered=True):
        self.client.send(b"M" + struct.pack("i", kind) + body.ljust(SIZE - 4, b"\0"))
        end = time.monotonic() + 10
        while answered:
            if (response := self.take(end - time.monotonic())) is not None:
                return response[4:]
            if time.monotonic() > end:
                raise RuntimeError("satip-client does not answer")

    def set(self, command, value=0):
        self.tell(SET_PROPERTY, struct.pack("I12xI", command, value))

    def tune(self, frequency, pids, asks_settings):
        self.tell(SET_VOLTAGE, struct.pack("B", 0))  # vertical
        self.tell(SET_TONE, struct.pack("B", 0))  # the high band
        if asks_settings:
            self.tell(GET_TUNE_SETTINGS)
        for command, value in (
            (CLEAR, 0),
            (DELIVERY, DVBS2),
            (FREQUENCY, (frequency - 10600) * 1000),
            (MODULATION, PSK_8),
            (SYMBOL_RATE, 22000000),
            (INNER_FEC, FEC_3_4),
            (ROLLOFF, 0),
            (PILOT, 0),
            (TUNE, 0),
        ):
            self.set(command, value)
        listed = [*pids, *[0xFFFF] * (30 - len(pids))]
        self.tell(PIDLIST, struct.pack("30H", *listed), answered=False)

    def follow(self, limit):
        """Read the status until something is decided."""
        began = time.monotonic()
        while True:
            status = struct.unpack("I", self.tell(READ_STATUS)[:4])[0]
            after = time.monotonic() - began
            for bit, end in ((HAS_LOCK, "lock"), (TIMED_OUT, "timed out")):
                if status & bit:
                    return end, after
            if after > limit:
                return "no answer yet", after
            time.sleep(0.05)

    def answer(self, question):
        self.received = 0
        if "listen" in question:
            end = time.monotonic() + question["listen"]
            while time.monotonic() < end:
                self.take(end - time.monotonic())
            return {"received": self.received}
        self.tune(question["frequency"], question["pids"], question["asks_settings"])
        end, after = self.follow(question["seconds"])
        return {"end": end, "after": round(after, 2), "received": self.received}


def listen(name, kind):
    """Return a socket. Its file is only there when it listens: start.sh waits for the file."""
    new = HERE / f"{name}.new"
    listener = socket.socket(socket.AF_UNIX, kind)
    listener.bind(str(new))
    listener.listen(32)
    new.rename(HERE / name)
    return listener


def serve():
    device = listen("vtuner", socket.SOCK_SEQPACKET)
    control = listen("control", socket.SOCK_STREAM)
    driver = Driver(device.accept()[0])
    while True:
        # Between two questions the stream goes on.
        for ready in select.select([driver.client, control], [], [])[0]:
            if ready is driver.client:
                driver.take(0)
                continue
            connection = control.accept()[0]
            with connection, connection.makefile("rw") as talk:
                try:
                    answer = driver.answer(json.loads(talk.readline()))
                except RuntimeError as error:
                    answer = {"error": str(error)}
                talk.write(json.dumps(answer))


def ask():
    with socket.socket(socket.AF_UNIX) as control:
        control.connect(str(HERE / "control"))
        control.sendall(sys.stdin.read().strip().encode() + b"\n")
        control.shutdown(socket.SHUT_WR)
        with control.makefile() as talk:
            print(talk.read())


if __name__ == "__main__":
    {"serve": serve, "ask": ask}[sys.argv[1]]()
