# SPDX-License-Identifier: GPL-2.0-or-later
"""The programs in the containers: the repeated stream, the web server, the SAT>IP server."""

import json
import re
import socket
import struct
import threading
import urllib.error
import urllib.request
from contextlib import contextmanager
from itertools import islice

import pytest
import satip
import ts
import web

from dvb_testfarm.services import media


@pytest.fixture(scope="module")
def stream():
    return ts.Stream(media("test.ts").read_bytes())


@contextmanager
def serving(server):
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield server.server_address
    finally:
        server.shutdown()
        server.server_close()


# The stream


def test_repeats_without_a_gap(stream):
    parts = list(islice(stream.parts(), 2 * len(stream.clocks) + 10))
    packets = [packet for _, some in parts for packet in some]

    assert stream.length == round(9.6 * ts.CLOCK)
    assert b"".join(packets[: len(stream.packets)]) == media("test.ts").read_bytes()
    counters, times = {}, []
    for packet in packets:
        pid = ts.pid_of(packet)
        if pid != 0x1FFF and packet[3] & 0x10:
            assert packet[3] & 15 == (counters.get(pid, packet[3] - 1) + 1) & 15
            counters[pid] = packet[3]
        if pid == 256 and (at := ts.stamps_of(packet)):
            times.append(ts.read_stamp(packet, at[-1]))  # in the order of decoding
    steps = {after - before for before, after in zip(times, times[1:], strict=False)}
    assert steps == {ts.CLOCK // 25}
    moments = [when for when, _ in parts]
    assert moments == sorted(moments) and moments[-1] > 19.2


def test_stamps():
    packet = bytearray(5)
    packet[0] = 0x31
    for value in (0, 1, 0x1_2345_6789, ts.WRAP - 1):
        ts.write_stamp(packet, 0, value)
        assert ts.read_stamp(packet, 0) == value
        assert [packet[at] & 1 for at in (0, 2, 4)] == [1, 1, 1]


@pytest.mark.parametrize("data", [b"", b"x" * 188, b"\x47" * 187, b"\x47" + bytes(187)])
def test_not_a_stream(data):
    with pytest.raises(ValueError):
        ts.Stream(data)


# The web server


@pytest.fixture
def site(tmp_path):
    (tmp_path / "secret").write_text("not for you")
    folder = tmp_path / "files"
    folder.mkdir()
    (folder / "ten").write_bytes(b"0123456789")
    (folder / "empty").touch()
    (folder / "test.ts").write_bytes(media("test.ts").read_bytes())
    handler = type("Handler", (web.Handler,), {"folder": folder.resolve()})
    with serving(web.Server(("127.0.0.1", 0), handler)) as (host, port):
        yield f"http://{host}:{port}"


@pytest.mark.parametrize(
    "asked, status, data",
    [
        (None, 200, b"0123456789"),
        ("bytes=2-4", 206, b"234"),
        ("bytes=7-", 206, b"789"),
        ("bytes=-3", 206, b"789"),
        ("bytes=8-99", 206, b"89"),
        ("bytes=10-", 416, b""),
    ],
)
def test_part_of_a_file(site, asked, status, data):
    request = urllib.request.Request(f"{site}/ten", headers={"Range": asked} if asked else {})
    try:
        answer = urllib.request.urlopen(request, timeout=10)
    except urllib.error.HTTPError as error:
        answer = error
    with answer:
        assert (answer.status, answer.read()) == (status, data)


def test_other_files(site):
    assert urllib.request.urlopen(f"{site}/empty", timeout=10).read() == b""
    for path in ("none", "../secret", "%2e%2e/secret", "live/none"):
        with pytest.raises(urllib.error.HTTPError, match="404"):
            urllib.request.urlopen(f"{site}/{path}", timeout=10)


def test_live(site):
    with urllib.request.urlopen(f"{site}/live/test.ts", timeout=10) as live:
        assert live.read(188 * 20) == media("test.ts").read_bytes()[: 188 * 20]


# The SAT>IP server


class Client:
    def __init__(self, address):
        self.connection = socket.create_connection(address, 10)
        self.file = self.connection.makefile("rb")
        self.url = "rtsp://{}:{}/".format(*address)

    def ask(self, method, path="", **headers):
        lines = [f"{method} {self.url}{path} RTSP/1.0", "CSeq: 7"]
        lines += [f"{name}: {value}" for name, value in headers.items()]
        self.connection.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        while (line := self.file.readline()).startswith(b"$"):  # not whole: skip the packet
            self.file.read(4 + int.from_bytes(line[2:4], "big") - len(line))
        answer = [line.decode().strip()]
        while line := self.file.readline().decode().strip():
            answer.append(line)
        return answer

    def packet(self):
        mark, channel, size = struct.unpack(">cBH", self.file.read(4))
        assert mark == b"$"
        return channel, self.file.read(size)

    def packets_until(self, condition):
        found = []
        while not found or not condition(*found[-1]):
            found.append(self.packet())
        return found


@pytest.fixture
def server(stream):
    @contextmanager
    def start(**options):
        with satip.Server(("127.0.0.1", 0), satip.Handler) as server:
            server.stream, server.options = stream, options
            with serving(server) as address:
                yield Client(address)

    return start


def lock_in(report):
    return int(re.search(rb";tuner=1,\d+,(\d),\d+,", report)[1])


INSIDE = {"Transport": "RTP/AVP/TCP;interleaved=0-1"}


def test_tune_and_receive(server):
    with server(lock_delay=1) as client:
        answer = client.ask("SETUP", "?src=1&freq=11494&pol=h&msys=dvbs2&pids=0", **INSIDE)
        assert answer[:2] == ["RTSP/1.0 200 OK", "CSeq: 7"]
        assert any(line.startswith("com.ses.streamID: ") for line in answer)
        client.ask("PLAY", "stream=1?addpids=256,257&delpids=0")

        packets = client.packets_until(lambda channel, data: channel == 0)

    reports = [data for channel, data in packets if channel == 1]
    assert [lock_in(report) for report in reports][:: len(reports) - 1] == [0, 1]
    assert b",11494,h,dvbs2," in reports[0] and reports[0].rstrip(b"\0").endswith(b";pids=256,257")
    length = struct.unpack(">H", reports[0][42:44])[0]
    assert len(reports[0]) == 28 + 16 + length  # the sender report, the header, the text
    media_packet = packets[-1][1]
    assert media_packet[:2] == bytes([0x80, 33])
    found = [media_packet[at : at + 188] for at in range(12, len(media_packet), 188)]
    assert {ts.pid_of(packet) for packet in found} <= {256, 257}


def test_frequency_without_a_signal(server):
    with server(frequencies=[11494]) as client:
        client.ask("SETUP", "?freq=12000&pids=all", **INSIDE)
        client.ask("PLAY", "stream=1")
        seen = [client.packet() for _ in range(4)]
        assert [(channel, lock_in(data)) for channel, data in seen] == [(1, 0)] * 4


def test_over_udp(server):
    with server() as client, socket.socket(type=socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(10)
        port = receiver.getsockname()[1]
        transport = f"RTP/AVP;unicast;client_port={port}-{port}"
        answer = client.ask("SETUP", "?freq=11494&pids=all", Transport=transport)
        assert f"Transport: {transport}" in answer
        client.ask("PLAY", "stream=1")
        while (data := receiver.recv(2048))[1] != 33:
            pass
        assert data[12] == 0x47


def test_other_questions(server):
    with server() as client:
        assert client.ask("PLAY", "stream=1")[0] == "RTSP/1.0 454 Session Not Found"
        assert "Public: OPTIONS, SETUP, PLAY, DESCRIBE, TEARDOWN" in client.ask("OPTIONS")
        assert client.ask("SETUP", "?freq=1")[0] == "RTSP/1.0 461 Unsupported Transport"
        client.ask("SETUP", "?freq=1", **INSIDE)
        assert client.ask("TEARDOWN", "stream=1")[0] == "RTSP/1.0 200 OK"


def test_needs_one_stream(tmp_path):
    with pytest.raises(RuntimeError, match="exactly one .ts file, got 0"):
        satip.prepare({}, tmp_path)
    (tmp_path / "a.ts").touch()
    assert json.loads(satip.prepare({"level": 3}, tmp_path)[-1]) == {"level": 3}
