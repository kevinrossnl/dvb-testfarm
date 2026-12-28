# SPDX-License-Identifier: GPL-2.0-or-later
"""Fetch single pictures from an address. The web server is here."""

import base64
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from dvb_testfarm.modules.capture import HttpSource, State, judge, main
from dvb_testfarm.outcome import NoResult
from dvb_testfarm.secrets import Secret

from . import pictures as made

LOGIN = "Basic " + base64.b64encode(b"viewer:not-a-real-password").decode()
MENU = made.jpeg(made.menu())
BLUE = made.menu(size=(640, 360))


class Server(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.asked = []

    def url(self, path):
        return f"http://127.0.0.1:{self.server_port}{path}"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.partition("?")[0]
        self.server.asked.append((self.path, self.headers.get("Authorization")))
        answers = {
            "/jpeg": (200, "image/jpeg", MENU),
            "/png": (200, "image/png", made.png(BLUE)),
            "/login-page": (200, "text/html", b"<html>Please log in</html>"),
            "/half": (200, "image/jpeg", MENU[:9000]),
            "/no-signal": (503, "text/plain", b"no signal"),
            "/empty": (204, "image/jpeg", b""),
            "/stream": (200, "multipart/x-mixed-replace; boundary=x", b"--x\r\n"),
        }
        if path == "/private":
            right = self.headers.get("Authorization") == LOGIN
            code, kind, data = answers["/jpeg"] if right else (401, "text/plain", b"")
        elif path == "/header":
            right = self.headers.get("X-Key") == "not-a-real-key"
            code, kind, data = answers["/jpeg"] if right else (403, "text/plain", b"")
        elif path == "/moved":
            self.send_response(302)
            self.send_header("Location", self.server.url("/jpeg"))
            self.end_headers()
            return
        else:
            code, kind, data = answers.get(path, (404, "text/plain", b""))
        self.send_response(code)
        self.send_header("Content-Type", kind)
        # One path promises more than it sends.
        self.send_header("Content-Length", str(len(data) + 100 * (path == "/cut-off")))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *arguments):
        pass


@pytest.fixture
def server():
    with Server() as found:
        thread = threading.Thread(target=found.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        yield found
        found.shutdown()
        thread.join()


def test_a_jpeg_and_a_png(server):
    shot = HttpSource(server.url("/jpeg")).take()
    assert (shot.data, shot.size) == (MENU, (1920, 1080))
    assert judge(shot).state is State.PICTURE
    assert HttpSource(server.url("/png?quality=80")).take().size == (640, 360)
    assert server.asked[-1][0] == "/png?quality=80"


def test_a_login(server):
    password = Secret("KVM_PASSWORD", "not-a-real-password")
    source = HttpSource(server.url("/private"), "viewer", password)

    assert source.take().data == MENU
    assert "viewer" not in repr(source) and "password" not in repr(source)


def test_a_secret_header(server):
    key = Secret("KVM_KEY", "not-a-real-key")

    assert HttpSource(server.url("/header"), headers={"X-Key": key}).take().data == MENU


@pytest.mark.parametrize(
    "path, why",
    [
        ("/private", "refuses the login"),
        ("/header", "refuses the login"),
        ("/nothing", "nothing at that address"),
        ("/no-signal", "answers 503"),  # it may as well be broken
        ("/login-page", "no picture"),
        ("/half", "no picture"),
        ("/empty", "no picture"),
        ("/moved", "answers 302"),
        ("/stream", "a stream, not one picture"),
    ],
)
def test_no_result(server, path, why):
    with pytest.raises(NoResult, match=why) as error:
        HttpSource(server.url(path)).take()
    assert "127.0.0.1" not in str(error.value)  # an address is private


def test_the_password_does_not_follow_a_redirect(server):
    password = Secret("KVM_PASSWORD", "not-a-real-password")
    with pytest.raises(NoResult):
        HttpSource(server.url("/moved"), "viewer", password).take()
    assert [path for path, _ in server.asked] == ["/moved"]


def test_no_proxy(server, monkeypatch):
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("no_proxy", "")

    assert HttpSource(server.url("/jpeg")).take().data == MENU


def test_nobody_answers():
    with Server() as closed:
        url = closed.url("/jpeg")
    with pytest.raises(NoResult, match="no answer") as error:
        HttpSource(url, timeout=2).take()
    assert "127.0.0.1" not in str(error.value)


def test_a_code_for_no_signal(server):
    assert HttpSource(server.url("/no-signal"), no_signal_codes=[503]).take().data is None
    assert HttpSource(server.url("/empty"), no_signal_codes=[204]).take().data is None


def test_a_picture_for_no_signal(server):
    """The same picture again, but noisy and compressed."""
    example = made.png(made.noisy(BLUE, 3))
    source = HttpSource(server.url("/png"), no_signal_pictures=[example])
    assert source.take().data is None

    source = HttpSource(server.url("/jpeg"), no_signal_pictures=[example])
    assert source.take().data == MENU


@pytest.mark.parametrize(
    "url", ["ftp://example.com/x", "http://me:pass@example.com/x", "example.com", "file:///etc"]
)
def test_a_wrong_address(url):
    with pytest.raises(ValueError):
        HttpSource(url)


def test_a_login_is_complete_and_hidden():
    with pytest.raises(ValueError):
        HttpSource("https://example.com/x", user="viewer")
    with pytest.raises(TypeError):
        HttpSource("https://example.com/x", user="viewer", password="in plain sight")


# On the command line


def test_try(server, tmp_path, capsys):
    code = main(
        ["--folder", str(tmp_path / "kept"), "try", server.url("/jpeg"), "--count=3", "--every=0"]
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "size: 1920x1080" in out and "type: image/jpeg" in out
    assert "pictures: 3 in" in out and "1 different" in out
    assert "together: still: 3 pictures" in out
    assert len(list((tmp_path / "kept").iterdir())) == 1


def test_try_with_a_login(server, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CAPTURE_PASSWORD", "not-a-real-password")
    options = ["--keep-hours=0", "try", server.url("/private"), "--user=viewer", "--count=1"]

    assert main(options) == 0
    monkeypatch.setenv("CAPTURE_PASSWORD", "something else")
    assert main(options) == 2
    done = capsys.readouterr()
    assert "refuses the login" in done.err
    assert "something else" not in done.err + done.out


def test_compare_on_the_command_line(server, tmp_path, capsys):
    screenshot = tmp_path / "screenshot.png"
    options = [f"--folder={tmp_path / 'kept'}", "compare", server.url("/jpeg"), str(screenshot)]
    screenshot.write_bytes(made.png(made.menu(size=(1280, 720))))
    assert main(options) == 0
    assert "use: Fit(left=0, top=0, right=1, bottom=1)" in capsys.readouterr().out

    screenshot.write_bytes(made.png(made.menu(chosen=5, size=(1280, 720))))
    assert main(options) == 1
    assert "all: different" in capsys.readouterr().out

    screenshot.write_bytes(made.png(made.film()))
    assert main(options) == 2
    assert "does not show" in capsys.readouterr().err
