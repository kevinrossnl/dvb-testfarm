# SPDX-License-Identifier: GPL-2.0-or-later
"""Calling OpenWebif, with a small web server in its place.

`dut.run` runs the command on this computer, so what a device would do is real.
"""

import json
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from dvb_testfarm.connect.openwebif import NoAnswer, OpenWebif
from dvb_testfarm.places.base import Result


class Echo(BaseHTTPRequestHandler):
    """Answers with the request itself."""

    def answer(self):
        if self.path == "/broken":
            self.close_connection = True
            return
        found = self.path != "/nothing"
        body = (
            b"\x89PNG\xff\x00"
            if self.path == "/picture"
            else json.dumps({"method": self.command, "target": self.path, "é": 1}).encode()
        )
        self.send_response(200 if found else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = answer

    def log_message(self, *arguments):
        pass


class Dut:
    """The part of a device that the client uses."""

    def __init__(self):
        self.waits = []  # how long each call was willing to wait for the start

    def check_change(self, what):
        pass

    def run(self, command, timeout):
        assert command[0] == "python3"
        self.waits.append(json.loads(command[-1])[-1])
        done = subprocess.run(
            [sys.executable, *command[1:]], capture_output=True, text=True, timeout=timeout
        )
        return Result(done.returncode, done.stdout, done.stderr)


@pytest.fixture
def server():
    with ThreadingHTTPServer(("127.0.0.1", 0), Echo) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        yield server
        server.shutdown()
        thread.join()


@pytest.fixture
def web(server):
    return OpenWebif(Dut(), port=server.server_port)


def test_answer(web):
    answer = web.get("/api/about")

    assert answer.status == 200
    assert answer.headers["content-type"] == "application/json"
    assert answer.json() == {"method": "GET", "target": "/api/about", "é": 1}
    assert json.loads(answer.text) == answer.json()


def test_body_that_is_not_text(web):
    assert web.get("/picture").body == b"\x89PNG\xff\x00"


def test_arguments_are_encoded_like_a_browser_does(web):
    # What encodeURIComponent makes of this text.
    text = "a b+c&d=e?#%41é/!'()*-_.~"
    encoded = "a%20b%2Bc%26d%3De%3F%23%2541%C3%A9%2F!'()*-_.~"

    assert web.get("/x", text=text).json()["target"] == f"/x?text={encoded}"
    assert web.post("/x", key="k", value="").json() == {
        "method": "POST",
        "target": "/x?key=k&value=",
        "é": 1,
    }


def test_path_is_sent_as_it_is(web):
    assert web.get("/x?text=a+b%2525").json()["target"] == "/x?text=a+b%2525"


def test_an_error_page_is_an_answer(web):
    assert web.get("/nothing").status == 404


def test_connection_that_breaks_is_no_answer(web):
    with pytest.raises(NoAnswer, match="GET /broken: .*RemoteDisconnected"):
        web.get("/broken")


@pytest.fixture
def port():
    """A port on which nothing listens."""
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))  # bound, but not listening: a connection is refused
        yield taken.getsockname()[1]


def test_nothing_there(port):
    with pytest.raises(NoAnswer, match=f"GET /: nothing listens on port {port}"):
        OpenWebif(Dut(), port=port, start_limit=0).get("/")


def test_waits_for_the_start_only_once(server, web):
    web.get("/")
    web.get("/")

    assert web.dut.waits == [60, 0]


def test_waits_until_it_has_started(tmp_path):
    """The first connections are refused: the server starts listening after the call began."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Echo, bind_and_activate=False)
    server.server_bind()

    class Starting(Dut):
        def run(self, command, timeout):
            tried = tmp_path / "tried"
            # Tell when a connection was refused, and only then start.
            script = command[3].replace(
                "time.sleep(0.1)", f"open({str(tried)!r}, 'w').close(); time.sleep(0.1)"
            )
            assert script != command[3]

            def start():
                while not tried.exists():
                    if stop.wait(0.01):
                        return
                server.server_activate()
                server.serve_forever()

            thread.append(threading.Thread(target=start))
            thread[0].start()
            return super().run([*command[:3], script, *command[4:]], timeout)

    thread, stop = [], threading.Event()
    try:
        assert OpenWebif(Starting(), port=server.server_port).get("/").status == 200
        server.shutdown()
    finally:
        stop.set()
        thread[0].join()
        server.server_close()
