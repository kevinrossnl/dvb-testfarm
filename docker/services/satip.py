# SPDX-License-Identifier: GPL-2.0-or-later
"""A SAT>IP server with one transponder: a file that repeats without end.

It speaks the part of SAT>IP that a client needs to tune and to receive: RTSP
with SETUP, PLAY, OPTIONS, DESCRIBE and TEARDOWN; RTP and RTCP, over UDP or
inside the RTSP connection. It does not announce itself on the network.

Options:
    lock_delay    seconds between tuning and lock (default 0)
    frequencies   the only frequencies with a signal, in MHz (default: all)
    level, quality   what it reports with a lock (default 200 and 15)
"""

import contextlib
import json
import re
import socket
import socketserver
import struct
import sys
import threading
import time
from itertools import count
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import ts

PORT = 554
REPORT = 0.2  # seconds between two reports about the signal
sessions = count(1)


def prepare(options, files):
    found = sorted(files.glob("*.ts"))
    if len(found) != 1:
        raise RuntimeError(f"needs exactly one .ts file, got {len(found)}")
    return [sys.executable, "-u", __file__, str(found[0]), json.dumps(options)]


def pids_in(text):
    return {int(pid) for pid in text.split(",") if pid.isdigit()}


class Tuner:
    """One session: what it is tuned to, and the thread that sends."""

    def __init__(self, stream, options, send):
        self.stream, self.options, self.send = stream, options, send
        self.id = next(sessions)
        self.tuned = {}  # freq, pol, sr and so on
        self.pids = set()  # None: all
        self.locks_at = None  # None: no signal
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.thread = None

    def ask(self, query):
        """Do what the query of a SETUP or PLAY says."""
        asked = dict(parse_qsl(query))
        pids, add, remove = (asked.pop(name, None) for name in ("pids", "addpids", "delpids"))
        with self.lock:
            if pids is not None:
                self.pids = None if pids == "all" else pids_in(pids)
            if self.pids is not None:
                self.pids = (self.pids | pids_in(add or "")) - pids_in(remove or "")
            if asked and asked != self.tuned:
                self.tuned = asked
                self.locks_at = time.monotonic() + self.options.get("lock_delay", 0)
                known = self.options.get("frequencies")
                if known is not None and float(asked.get("freq", 0)) not in map(float, known):
                    self.locks_at = None
                print("tune", json.dumps(asked), flush=True)

    def locked(self):
        return self.locks_at is not None and time.monotonic() >= self.locks_at

    def play(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    def _run(self):
        with contextlib.suppress(OSError):  # the client left
            began = time.monotonic()
            number, reported, next_report = 0, None, 0
            for when, packets in self.stream.parts():
                if self.stopped.wait(max(0, began + when - time.monotonic())):
                    return
                with self.lock:
                    locked, pids = self.locked(), self.pids
                    report = self.report(locked)
                if locked != reported or time.monotonic() >= next_report:
                    self.send(1, report)
                    reported, next_report = locked, time.monotonic() + REPORT
                if not locked:
                    continue
                if pids is not None:
                    packets = [packet for packet in packets if ts.pid_of(packet) in pids]
                for at in range(0, len(packets), 7):
                    header = struct.pack(
                        ">BBHII", 0x80, 33, number & 0xFFFF, int(when * ts.CLOCK) % 2**32, self.id
                    )
                    self.send(0, header + b"".join(packets[at : at + 7]))
                    number += 1

    def report(self, locked):
        """Return the RTCP packets: a sender report, and the state of the tuner as text."""
        tuned = self.tuned
        names = ("freq", "pol", "msys", "mtype", "plts", "ro", "sr", "fec")
        level, quality = self.options.get("level", 200), self.options.get("quality", 15)
        values = [level if locked else 0, int(locked), quality if locked else 0]
        values += [tuned.get(name, "") for name in names]
        pids = "all" if self.pids is None else ",".join(map(str, sorted(self.pids)))
        text = f"ver=1.0;src={tuned.get('src', 1)};tuner=1,{','.join(map(str, values))};pids={pids}"
        text = text.encode()
        text += bytes(-len(text) % 4)
        sender = struct.pack(">BBHIIIIII", 0x80, 200, 6, self.id, 0, 0, 0, 0, 0)
        return (
            sender
            + struct.pack(
                ">BBHI4sHH", 0x80, 204, 3 + len(text) // 4, self.id, b"SES1", 0, len(text)
            )
            + text
        )

    def stop(self):
        self.stopped.set()


class Handler(socketserver.StreamRequestHandler):
    """One RTSP connection, with at most one session."""

    def setup(self):
        super().setup()
        self.tuner = self.udp = None
        self.writing = threading.Lock()

    def handle(self):
        with contextlib.suppress(OSError):
            while request := self.read_request():
                self.answer(*request)

    def finish(self):
        self.end_session()
        with contextlib.suppress(OSError):
            super().finish()

    def end_session(self):
        if self.tuner:
            self.tuner.stop()
        if self.udp:
            self.udp.close()
        self.tuner = self.udp = None

    def read_request(self):
        while line := self.rfile.readline():
            if line[:1] == b"$":  # a report of the client inside the connection
                while len(line) < 4:
                    line += self.rfile.read(1)
                self.rfile.read(max(0, 4 + int.from_bytes(line[2:4], "big") - len(line)))
            elif words := line.decode("latin-1").split():
                break
        else:
            return None
        headers = {}
        while (line := self.rfile.readline().decode("latin-1").strip()) != "":
            name, _, value = line.partition(":")
            headers[name.strip().lower()] = value.strip()
        method, url = (*words, "")[:2]
        print(method, url, flush=True)
        return method, urlsplit(url), headers

    def reply(self, headers, code="200 OK", body="", **more):
        lines = [f"RTSP/1.0 {code}", f"CSeq: {headers.get('cseq', 0)}"]
        lines += [f"{name}: {value}" for name, value in more.pop("fields", {}).items()]
        if body:
            lines += ["Content-Type: application/sdp", f"Content-Length: {len(body)}"]
        with self.writing:
            self.wfile.write(("\r\n".join(lines) + "\r\n\r\n" + body).encode())

    def answer(self, method, url, headers):
        if method == "OPTIONS":
            methods = "OPTIONS, SETUP, PLAY, DESCRIBE, TEARDOWN"
            self.reply(headers, fields={"Public": methods})
        elif method == "SETUP":
            self.answer_setup(url, headers)
        elif method == "DESCRIBE":
            self.reply(headers, body="v=0\r\ns=SatIPServer:1 1,0,0\r\nt=0 0\r\n")
        elif self.tuner is None:
            self.reply(headers, "454 Session Not Found")
        elif method == "PLAY":
            self.tuner.ask(url.query)
            self.reply(headers, fields={"Session": self.session})
            self.tuner.play()
        elif method == "TEARDOWN":
            self.reply(headers, fields={"Session": self.session})
            self.end_session()
        else:
            self.reply(headers, "405 Method Not Allowed")

    @property
    def session(self):
        return f"{self.tuner.id:08d}"

    def answer_setup(self, url, headers):
        transport = headers.get("transport", "")
        ports = re.search(r"client_port=(\d+)-(\d+)", transport)
        if "TCP" in transport:
            send, more = self.send_inside, "RTP/AVP/TCP;interleaved=0-1"
        elif ports:
            udp = socket.socket(self.request.family, socket.SOCK_DGRAM)
            targets = [(self.client_address[0], int(port)) for port in ports.groups()]
            more = f"RTP/AVP;unicast;client_port={ports[1]}-{ports[2]}"

            def send(channel, data):
                with contextlib.suppress(ConnectionRefusedError):  # nobody listens there now
                    udp.sendto(data, targets[channel])
        else:
            self.reply(headers, "461 Unsupported Transport")
            return
        self.end_session()
        self.udp = udp if ports and "TCP" not in transport else None
        self.tuner = Tuner(self.server.stream, self.server.options, send)
        self.tuner.ask(url.query)
        self.reply(
            headers,
            fields={
                "Session": f"{self.session};timeout=60",
                "Transport": more,
                "com.ses.streamID": self.tuner.id,
            },
        )

    def send_inside(self, channel, data):
        with self.writing:
            self.wfile.write(struct.pack(">cBH", b"$", channel, len(data)) + data)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main(file, options):
    options = json.loads(options)
    with Server(("", PORT), Handler) as server:
        server.stream, server.options = ts.Stream(Path(file).read_bytes()), options
        server.serve_forever()


if __name__ == "__main__":
    main(*sys.argv[1:])
