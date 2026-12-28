# SPDX-License-Identifier: GPL-2.0-or-later
"""The other side of the pretended tuners: what is on air, the tuners and the demuxes.

    tuner.py serve        wait for programs that open a device, and for questions
    tuner.py ask          pass a question (JSON) from standard input; print the answer

tuner.c gives a program that opens /dev/dvb/adapter0/... a socket to here. What is
on air is a list of transport streams, each with the parameters of a transponder.
A tuner gets a lock when it is tuned to one of them. The stream then starts at its
beginning, and starts again when it is over, so what a program sees does not
depend on the moment. It goes at its own speed.

Questions:

    {"on_air": [{"system": "dvb-s", "frequency": kHz, "polarisation": "h" or "v",
                 "symbol_rate": per second, "file": PATH, "rate": bits per second,
                 "lock_delay": seconds,
                 "exactly": [[property, [values that give a lock]], ...]}, ...]}
    {"signal": true or false, "tuner": number}       plug the cable in or out
    {"asked": true}                                  what programs asked of the tuners
"""

import bisect
import json
import selectors
import socket
import struct
import sys
import time
from pathlib import Path

HERE = Path("/opt/dvb-testfarm/pretend-tuner")
PACKET = 188
PIECE = 40 * PACKET  # what a program gets at once of a stream
EVERY = 0.02  # seconds between two pieces
LNB = {True: 10600000, False: 9750000}  # kHz, with and without the tone

EINVAL, ENODEV, EOPNOTSUPP = 22, 19, 95

# From linux/dvb/frontend.h and dmx.h; the lowest 16 bits of a request.
FE_GET_INFO, FE_BURST, FE_DISEQC, FE_SET_TONE, FE_SET_VOLTAGE, FE_HIGH_VOLTAGE = (
    0x6F3D, 0x6F41, 0x6F3F, 0x6F42, 0x6F43, 0x6F44,
)  # fmt: skip
FE_READ_STATUS, FE_READ_BER, FE_READ_STRENGTH, FE_READ_SNR, FE_READ_ERRORS = (
    0x6F45, 0x6F46, 0x6F47, 0x6F48, 0x6F49,
)  # fmt: skip
FE_SET_PROPERTY, FE_GET_PROPERTY = 0x6F52, 0x6F53
DMX_START, DMX_STOP, DMX_SET_FILTER, DMX_SET_PES_FILTER, DMX_SET_BUFFER_SIZE = (
    0x6F29, 0x6F2A, 0x6F2B, 0x6F2C, 0x6F2D,
)  # fmt: skip
DMX_SET_SOURCE, DMX_GET_STC, DMX_ADD_PID, DMX_REMOVE_PID = 0x6F31, 0x6F32, 0x6F33, 0x6F34
IMMEDIATE_START = 4
TO_DECODER, STREAM_TO_DEMUX = 0, 3

TUNE, CLEAR, FREQUENCY, SYMBOL_RATE, SYSTEM, API_VERSION, SYSTEMS, STRENGTH, CNR = (
    1, 2, 3, 8, 17, 35, 44, 62, 63,
)  # fmt: skip
PROPERTY = struct.Struct("<I12x56si")
LOCKED = 0x1F  # signal, carrier, viterbi, sync, lock
VOLTAGE_18, TONE_ON = 1, 0


class Kind:
    def __init__(self, name, type, systems, lowest, highest, can=0x10000000):
        self.name, self.type, self.systems = name, type, systems
        self.info = struct.pack(
            "<128s10I",
            f"Pretend {name}".encode(),
            type, lowest, highest, 0, 0, 1000000, 45000000, 0, 0, can,
        )  # fmt: skip


# The order of the tuners. In satellite frequencies are in kHz, elsewhere in Hz.
KINDS = [
    # This one can also choose a stream (FE_CAN_MULTISTREAM).
    Kind("DVB-S2", 0, {5: "dvb-s", 6: "dvb-s"}, 950000, 2150000, 0x14000000),
    Kind("DVB-C", 1, {1: "dvb-c"}, 47000000, 862000000),
    Kind("DVB-T2", 2, {3: "dvb-t", 16: "dvb-t"}, 47000000, 862000000),
]
DEMUXES = 4


def sections_in(data):
    """Give (number of the packet that completes it, pid, section) for a stream."""
    unfinished = {}
    for number in range(len(data) // PACKET):
        packet = data[number * PACKET : (number + 1) * PACKET]
        pid = (packet[1] & 0x1F) << 8 | packet[2]
        if pid == 0x1FFF or not packet[3] & 0x10 or packet[1] & 0x80:
            continue
        at = 5 + packet[4] if packet[3] & 0x20 else 4
        payload = packet[at:]
        if packet[1] & 0x40:
            if payload[:3] == b"\0\0\1" or not payload:  # picture or sound
                unfinished.pop(pid, None)
                continue
            before, payload = payload[1 : 1 + payload[0]], payload[1 + payload[0] :]
            if pid in unfinished:
                yield from finish(number, pid, unfinished.pop(pid) + before)
            unfinished[pid] = b""
        elif pid not in unfinished:
            continue
        rest = unfinished[pid] + payload
        for section in cut(rest):
            yield number, pid, section
            rest = rest[len(section) :]
        if rest[:1] == b"\xff":  # nothing more in this packet
            del unfinished[pid]
        else:
            unfinished[pid] = rest


def finish(number, pid, data):
    for section in cut(data):
        yield number, pid, section


def cut(data):
    at = 0
    while len(data) >= at + 3 and data[at] != 0xFF:
        end = at + 3 + ((data[at + 1] & 0x0F) << 8 | data[at + 2])
        if len(data) < end:
            return
        yield data[at:end]
        at = end


class Broadcast:
    """One transponder: its parameters, and the stream on it."""

    def __init__(self, system, frequency, file, rate, **rest):
        self.system, self.frequency = system, frequency
        self.polarisation = rest.pop("polarisation", None)
        self.symbol_rate = rest.pop("symbol_rate", None)
        self.lock_delay = rest.pop("lock_delay", 0.1)
        self.exactly = rest.pop("exactly", [])
        if rest:
            raise ValueError(f"unknown: {', '.join(rest)}")
        self.data = Path(file).read_bytes()
        if not self.data or len(self.data) % PACKET or set(self.data[::PACKET]) != {0x47}:
            raise ValueError(f"{file}: not a transport stream of whole packets of 188 bytes")
        self.step = PACKET * 8 / rate  # seconds for one packet
        self.length = len(self.data) // PACKET * self.step
        self.sections = [
            ((number + 1) * self.step, pid, section)
            for number, pid, section in sections_in(self.data)
        ]

    def fits(self, wanted, properties):
        def near(ours, asked, limit):
            return ours is None or abs(ours - asked) <= limit

        return (
            self.system == wanted["system"]
            and near(self.frequency, wanted["frequency"], 5000)
            and self.polarisation in (None, wanted["polarisation"])
            and near(self.symbol_rate, wanted["symbol_rate"], 50000)
            and all(properties.get(name) in values for name, values in self.exactly)
        )

    def matching(self, pid, data, mask, mode):
        """Return the times and the sections that pass a filter of the kernel."""
        # The filter skips the two bytes with the length.
        rules = [
            (at if at == 0 else at + 2, data[at], mask[at], mode[at])
            for at in range(16)
            if mask[at]
        ]
        found = []
        for when, of, section in self.sections:
            if of != pid:
                continue
            same, differs, some = True, False, False
            for at, value, bits, inverted in rules:
                difference = (section[at] if at < len(section) else 0) ^ value
                same = same and not difference & bits & ~inverted
                some = some or bool(bits & inverted)
                differs = differs or bool(difference & bits & inverted)
            if same and (differs or not some):
                found.append((when, section))
        return found

    def with_pids(self, pids):
        found = []
        for number in range(len(self.data) // PACKET):
            packet = self.data[number * PACKET : (number + 1) * PACKET]
            if ((packet[1] & 0x1F) << 8 | packet[2]) in pids:
                found.append(((number + 1) * self.step, packet))
        return found


class Tuner:
    def __init__(self, farm, number, kind):
        self.farm, self.number, self.kind = farm, number, kind
        self.connected = True
        self.voltage = self.tone = None
        self.properties = {}
        self.wanted = self.broadcast = None
        self.locks_at = None  # when there will be a lock
        self.since = None  # when the lock came, and the stream began

    @property
    def status(self):
        return 0 if self.since is None else LOCKED

    def tune(self):
        properties = self.properties
        system = self.kind.systems.get(properties.get(SYSTEM))
        frequency = properties.get(FREQUENCY, 0)
        polarisation = None
        if system == "dvb-s":
            frequency += LNB[self.tone == TONE_ON]
            polarisation = "h" if self.voltage == VOLTAGE_18 else "v"
        else:
            frequency //= 1000
        self.wanted = {
            "system": system,
            "frequency": frequency,
            "polarisation": polarisation,
            "symbol_rate": properties.get(SYMBOL_RATE, 0),
        }
        self.since = None
        # The names of the properties are text in JSON.
        rest = {str(name): value for name, value in properties.items()}
        self.farm.asked.append({"tuner": self.number, "tune": self.wanted, "properties": rest})
        self.search()

    def search(self):
        """Look what is on air at the frequency that a program asked for."""
        self.broadcast = self.locks_at = None
        if self.wanted and self.connected:
            for broadcast in self.farm.on_air:
                if broadcast.fits(self.wanted, self.properties):
                    self.broadcast = broadcast
                    self.locks_at = time.monotonic() + broadcast.lock_delay
                    break
        if self.broadcast is None and self.since is not None:
            self.since = None
            self.farm.changed(self)

    def tick(self, now):
        if self.locks_at is not None and now >= self.locks_at:
            self.since, self.locks_at = now, None
            self.farm.changed(self)
        return self.locks_at

    def closed(self):
        """Nobody uses this tuner any more, so it is switched off."""
        self.wanted = self.broadcast = self.locks_at = self.since = None
        self.properties = {}
        self.farm.changed(self)


class Handle:
    """A device that a program has opened."""

    def __init__(self, farm, control, data):
        self.farm, self.control, self.data = farm, control, data

    def tick(self, now):
        return None

    def send(self, data):
        try:
            self.data.send(data)
        except BlockingIOError:
            self.farm.lost += 1  # it does not read; a real driver loses data too
        except OSError:
            pass  # it is closing the device


class TunerHandle(Handle):
    def __init__(self, farm, control, data, number):
        super().__init__(farm, control, data)
        self.tuner = farm.tuners[number]

    def event(self):
        # struct dvb_frontend_event: the status, and parameters that nobody uses.
        self.send(struct.pack("<I36x", self.tuner.status))

    def ioctl(self, request, size, value, data):
        tuner = self.tuner
        if request == FE_GET_INFO:
            return tuner.kind.info
        if request == FE_SET_TONE:
            tuner.tone = value
        elif request == FE_SET_VOLTAGE:
            tuner.voltage = value
        elif request == FE_DISEQC:
            length = data[6]
            self.farm.asked.append({"tuner": tuner.number, "diseqc": data[:length].hex()})
        elif request in (FE_BURST, FE_HIGH_VOLTAGE):
            pass
        elif request == FE_READ_STATUS:
            return struct.pack("<I", tuner.status)
        elif request in (FE_READ_BER, FE_READ_ERRORS):
            return struct.pack("<I", 0)
        elif request in (FE_READ_STRENGTH, FE_READ_SNR):
            return struct.pack("<H", 0xC000 if tuner.status else 0)
        elif request == FE_SET_PROPERTY:
            for command, content, _ in PROPERTY.iter_unpack(data):
                if command == CLEAR:
                    tuner.properties = {}
                elif command == TUNE:
                    tuner.tune()
                else:
                    tuner.properties[command] = struct.unpack_from("<I", content)[0]
        elif request == FE_GET_PROPERTY:
            return b"".join(
                PROPERTY.pack(command, self.property(command), 0)
                for command, _, _ in PROPERTY.iter_unpack(data)
            )
        else:
            return EOPNOTSUPP
        return b""

    def property(self, command):
        if command == API_VERSION:
            return struct.pack("<I", 0x050B)
        if command == SYSTEMS:
            systems = bytes(self.tuner.kind.systems)
            return struct.pack("<32sI", systems, len(systems))
        if command == CNR and self.tuner.status:
            return struct.pack("<BBq", 1, 1, 14000)  # in 0.001 dB
        if command == STRENGTH and self.tuner.status:
            return struct.pack("<BBQ", 1, 2, 0xC000)  # of 0xffff
        return struct.pack("<I", self.tuner.properties.get(command, 0))


class DemuxHandle(Handle):
    def __init__(self, farm, control, data, number):
        super().__init__(farm, control, data)
        self.number = number
        self.stop()

    def stop(self):
        self.select = None  # a function that gives [(time, data)] of a broadcast
        self.pids = set()
        self.whole = False  # packets, not sections
        self.active = False
        self.parts = None

    @property
    def tuner(self):
        source = self.farm.sources[self.number]
        return self.farm.tuners[source] if source < len(self.farm.tuners) else None

    def ioctl(self, request, size, value, data):
        if request == DMX_STOP:
            self.stop()
        elif request == DMX_START:
            self.active = True
        elif request == DMX_SET_BUFFER_SIZE:
            pass
        elif request == DMX_SET_SOURCE:
            self.farm.sources[self.number] = struct.unpack("<I", data)[0]
            self.farm.source_changed(self.number)
        elif request == DMX_SET_FILTER:
            pid, value, mask, mode, _, flags = struct.unpack("<H16s16s16s2xII", data)
            self.select = lambda broadcast: broadcast.matching(pid, value, mask, mode)
            self.active = bool(flags & IMMEDIATE_START)
        elif request == DMX_SET_PES_FILTER:
            pid, _, output, _, flags = struct.unpack("<H2x4I", data)
            if output == TO_DECODER:
                return b""  # there is no picture and no sound
            if output != STREAM_TO_DEMUX:
                return EOPNOTSUPP
            self.pids = {pid}
            self.whole = True
            self.select = lambda broadcast: broadcast.with_pids(self.pids)
            self.active = bool(flags & IMMEDIATE_START)
        elif request == DMX_ADD_PID:
            self.pids.add(struct.unpack("<H", data)[0])
        elif request == DMX_REMOVE_PID:
            self.pids.discard(struct.unpack("<H", data)[0])
        else:
            return EOPNOTSUPP
        self.restart()
        return b""

    def restart(self):
        """Go on from where the stream is now, with what this program asks for."""
        self.parts = None
        tuner = self.tuner
        if not self.active or not self.select or not tuner or tuner.since is None:
            return
        self.length = tuner.broadcast.length
        self.began = tuner.since
        self.parts = self.select(tuner.broadcast)
        self.times = [when for when, _ in self.parts]
        passed = time.monotonic() - self.began
        self.cycle = int(passed // self.length)
        self.next = bisect.bisect(self.times, passed % self.length)

    def tick(self, now):
        """Send what is due; return when there is more."""
        if not self.parts:
            return None
        packets = []
        while True:
            if self.next == len(self.parts):
                self.next = 0
                self.cycle += 1
            due = self.began + self.cycle * self.length + self.times[self.next]
            if due > now:
                break
            part = self.parts[self.next][1]
            self.next += 1
            if self.whole:
                packets.append(part)
            else:
                self.send(part)
        for at in range(0, len(packets), PIECE // PACKET):
            self.send(b"".join(packets[at : at + PIECE // PACKET]))
        return max(due, now + EVERY) if self.whole else due


def listen(name, kind):
    """Return a socket. Its file is only there when it listens: start.sh waits for the file."""
    new = HERE / f"{name}.new"
    listener = socket.socket(socket.AF_UNIX, kind)
    listener.bind(str(new))
    listener.listen(32)
    new.rename(HERE / name)
    return listener


class Farm:
    def __init__(self):
        self.on_air = []
        self.tuners = [Tuner(self, number, kind) for number, kind in enumerate(KINDS)]
        self.sources = [0] * DEMUXES
        self.handles = {}  # by control socket
        self.asked = []
        self.lost = 0
        self.selector = selectors.DefaultSelector()

    def changed(self, tuner):
        """There is a lock now, or no longer."""
        for handle in self.handles.values():
            if handle.tuner is not tuner:
                continue
            if isinstance(handle, TunerHandle):
                handle.event()
            else:
                handle.restart()

    def source_changed(self, number):
        for handle in self.handles.values():
            if isinstance(handle, DemuxHandle) and handle.number == number:
                handle.restart()

    def opened(self, listener):
        control = listener.accept()[0]
        name = control.recv(256).decode().rpartition("/")[2]
        kind = name.rstrip("0123456789")
        number = int(name[len(kind) :] or 0)
        kinds = {"frontend": (TunerHandle, len(self.tuners)), "demux": (DemuxHandle, DEMUXES)}
        if kind not in kinds or number >= kinds[kind][1]:
            control.send(struct.pack("<i", ENODEV))
            control.close()
            return
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        ours.setblocking(False)
        ours.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
        self.handles[control] = kinds[kind][0](self, control, ours, number)
        socket.send_fds(control, [struct.pack("<i", 0)], [theirs.fileno()])
        theirs.close()
        self.selector.register(control, selectors.EVENT_READ, self.answer)

    def answer(self, control):
        handle = self.handles[control]
        try:
            message = control.recv(65536)
        except ConnectionError:
            message = b""
        if not message:
            self.selector.unregister(control)
            del self.handles[control]
            control.close()
            handle.data.close()
            if isinstance(handle, TunerHandle) and not any(
                isinstance(other, TunerHandle) and other.tuner is handle.tuner
                for other in self.handles.values()
            ):
                handle.tuner.closed()
            return
        request, size, value = struct.unpack_from("<IIQ", message)
        result = handle.ioctl(request & 0xFFFF, size, value, message[16:])
        error, data = (result, b"") if isinstance(result, int) else (0, result)
        control.send(struct.pack("<i", error) + data)

    def questioned(self, listener):
        connection = listener.accept()[0]
        with connection, connection.makefile("rw") as talk:
            try:
                answer = self.question(json.loads(talk.readline()))
            except (OSError, TypeError, ValueError, LookupError) as error:
                answer = {"error": f"{type(error).__name__}: {error}"}
            talk.write(json.dumps(answer))

    def question(self, question):
        if "on_air" in question:
            self.on_air = [Broadcast(**each) for each in question["on_air"]]
            for tuner in self.tuners:
                tuner.search()
        elif "signal" in question:
            tuner = self.tuners[question["tuner"]]
            tuner.connected = question["signal"]
            tuner.search()
        elif "asked" in question:
            return {"asked": self.asked, "lost": self.lost}
        else:
            raise ValueError("unknown question")
        return {}

    def serve(self):
        for name, call, kind in (
            ("socket", self.opened, socket.SOCK_SEQPACKET),
            ("control", self.questioned, socket.SOCK_STREAM),
        ):
            listener = listen(name, kind)
            self.selector.register(listener, selectors.EVENT_READ, call)
        while True:
            now = time.monotonic()
            # A tuner first: its lock starts what the demuxes send.
            moments = [tuner.tick(now) for tuner in self.tuners]
            moments += [handle.tick(now) for handle in self.handles.values()]
            due = [moment for moment in moments if moment is not None]
            limit = max(0, min(due) - time.monotonic()) if due else None
            for key, _ in self.selector.select(limit):
                key.data(key.fileobj)


def ask():
    with socket.socket(socket.AF_UNIX) as control:
        control.connect(str(HERE / "control"))
        control.sendall(sys.stdin.read().strip().encode() + b"\n")
        control.shutdown(socket.SHUT_WR)
        with control.makefile() as talk:
            print(talk.read())


if __name__ == "__main__":
    {"serve": lambda: Farm().serve(), "ask": ask}[sys.argv[1]]()
