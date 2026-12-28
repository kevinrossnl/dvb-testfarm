# SPDX-License-Identifier: GPL-2.0-or-later
"""Runs on a receiver: does what dish.py asks of a tuner that nobody uses.

    python3 -c SOURCE FRONTEND DEMUX STEPS

It writes nothing on the receiver and does not talk to enigma2. The answers to the steps
`tune` and `read` are printed as JSON. Code 16: the tuner is in use. Python 3 is enough.
"""

import ctypes
import errno
import fcntl
import json
import os
import select
import struct
import sys
import time

# From linux/dvb/frontend.h and dmx.h.
WRITE, READ = 1, 2


def request(way, number, size):
    return way << 30 | size << 16 | ord("o") << 8 | number


POINTER = struct.calcsize("P")
FE_DISEQC, FE_SET_TONE, FE_SET_VOLTAGE = request(WRITE, 63, 7), request(0, 66, 0), request(0, 67, 0)
FE_READ_STATUS = request(READ, 69, 4)
FE_SET_PROPERTY = request(WRITE, 82, struct.calcsize("IP"))
DMX_SET_FILTER, DMX_SET_BUFFER_SIZE = request(WRITE, 43, 60), request(0, 45, 0)
DMX_SET_SOURCE = request(WRITE, 49, 4)
CHECK_CRC, IMMEDIATE_START = 1, 4
CLEAR, TUNE, LOCK = 2, 1, 0x10
VOLTAGES = {13: 0, 18: 1, 0: 2}
IN_USE = 16


def set_properties(frontend, wanted):
    # struct dtv_property, packed: command, 12 bytes, the value in 48 bytes and a pointer, result
    each = struct.Struct(f"<I12xI{44 + POINTER + 4}x")
    data = b"".join(each.pack(command, value) for command, value in wanted)
    memory = ctypes.create_string_buffer(data, len(data))
    fcntl.ioctl(frontend, FE_SET_PROPERTY, struct.pack("IP", len(wanted), ctypes.addressof(memory)))


def tune(frontend, step):
    try:
        set_properties(frontend, [(CLEAR, 0)])
        set_properties(frontend, [tuple(each) for each in step["properties"]] + [(TUNE, 0)])
    except OSError as error:  # the driver refuses these values
        return {"lock": None, "error": str(error)}
    start, good = time.monotonic(), 0
    while time.monotonic() - start < step["limit"]:
        status = struct.unpack("I", fcntl.ioctl(frontend, FE_READ_STATUS, bytes(4)))[0]
        good = good + 1 if status & LOCK else 0
        if good == 3:  # not a lock that is gone at once
            return {"lock": round(time.monotonic() - start, 2), "error": None}
        time.sleep(0.05)
    return {"lock": None, "error": None}


def complete(found, pids):
    """Tell whether something came on every pid, and all parts of every table that began."""
    tables = {}
    for pid, section in found:
        if len(section) > 8 and section[1] & 0x80:  # it is one of a numbered row
            # Two networks can use the same number for their SDT: that is told by the ninth byte.
            network = section[8:10] if section[0] in (0x42, 0x46) else b""
            key = pid, section[0], section[3:6], network
            tables.setdefault(key, (section[7], set()))[1].add(section[6])
    return {key[0] for key in tables} >= set(pids) and all(
        len(numbers) > last for last, numbers in tables.values()
    )


def read(source, demux, step):
    """Return the sections that come, each of them once.

    It takes `least` seconds, and then goes on until all is complete, up to `seconds`.
    """
    found, opened, poller = {}, {}, select.poll()
    try:
        for pid in step["pids"]:
            fd = os.open(f"/dev/dvb/adapter0/demux{demux}", os.O_RDWR | os.O_NONBLOCK)
            opened[fd] = pid
            fcntl.ioctl(fd, DMX_SET_SOURCE, struct.pack("i", source))
            fcntl.ioctl(fd, DMX_SET_BUFFER_SIZE, 256 * 1024)
            flags = CHECK_CRC | IMMEDIATE_START
            fcntl.ioctl(fd, DMX_SET_FILTER, struct.pack("<H48x2xII", pid, 0, flags))
            poller.register(fd, select.POLLIN)
        start = time.monotonic()
        while time.monotonic() - start < step["seconds"]:
            if time.monotonic() - start >= step["least"] and complete(found, step["pids"]):
                break
            for fd, _ in poller.poll(200):
                try:
                    section = os.read(fd, 4096)
                    if section:
                        found[opened[fd], section] = None
                except OSError:  # it came faster than we read; it comes again
                    time.sleep(0.01)
    finally:
        for fd in opened:
            os.close(fd)
    return {"sections": [[pid, section.hex()] for pid, section in found]}


def main(number, demux, steps):
    try:
        frontend = os.open(f"/dev/dvb/adapter0/frontend{number}", os.O_RDWR | os.O_NONBLOCK)
    except OSError as error:
        if error.errno == errno.EBUSY:
            sys.exit(IN_USE)
        raise
    answers = []
    try:
        for step in steps:
            what = step["do"]
            if what == "voltage":
                fcntl.ioctl(frontend, FE_SET_VOLTAGE, VOLTAGES[step["volt"]])
            elif what == "tone":
                fcntl.ioctl(frontend, FE_SET_TONE, 0 if step["on"] else 1)
            elif what == "diseqc":
                command = bytes.fromhex(step["command"])
                fcntl.ioctl(
                    frontend, FE_DISEQC, command.ljust(6, b"\0") + struct.pack("B", len(command))
                )
            elif what == "wait":
                time.sleep(step["seconds"])
            elif what == "tune":
                answers.append(tune(frontend, step))
            elif answers and answers[-1].get("lock") is not None:
                answers.append(read(number, demux, step))
            else:
                answers.append({"sections": []})
    finally:
        try:
            fcntl.ioctl(frontend, FE_SET_TONE, 1)
            fcntl.ioctl(frontend, FE_SET_VOLTAGE, VOLTAGES[0])
        finally:
            os.close(frontend)
    print(json.dumps(answers))


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]), json.loads(sys.argv[3]))
