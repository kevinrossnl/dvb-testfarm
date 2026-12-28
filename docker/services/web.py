# SPDX-License-Identifier: GPL-2.0-or-later
"""A web server for files, such as packages, and for live streams.

/NAME        the file, also a part of it (Range), so that a player can seek
/live/NAME   a transport stream, repeated without end, at its own speed
"""

import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import ts

PORT = 8000
TYPES = {".ts": "video/mp2t", ".mkv": "video/x-matroska", ".srt": "text/plain; charset=utf-8"}


def prepare(options, files):
    return [sys.executable, "-u", __file__, str(files), str(PORT)]


def part_of(text, size):
    """Return (first, last) for a Range header; None when it cannot be satisfied."""
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", text)
    if not match or not any(match.groups()):
        return 0, size - 1  # a form we do not know may be ignored
    if not match[1]:
        first, last = max(0, size - int(match[2])), size - 1
    else:
        first, last = int(match[1]), min(int(match[2] or size), size - 1)
    return (first, last) if first <= last else None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    folder = None

    def log_message(self, format, *words):
        print(self.command, self.path, *words[1:2], flush=True)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = unquote(urlsplit(self.path).path).lstrip("/")
        live = path.startswith("live/")
        file = (self.folder / path.removeprefix("live/")).resolve()
        if not file.is_relative_to(self.folder) or not file.is_file():
            self.send_error(404)
        elif live:
            self.send_live(file)
        else:
            self.send_file(file)

    def send_file(self, file):
        size = file.stat().st_size
        first, last, asked = 0, size - 1, self.headers.get("Range")
        if asked and size:
            part = part_of(asked, size)
            if part is None:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            first, last = part
        self.send_response(206 if asked and size else 200)
        self.send_header("Content-Type", TYPES.get(file.suffix, "application/octet-stream"))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(last - first + 1))
        if asked and size:
            self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
        self.end_headers()
        if self.command == "GET":
            with file.open("rb") as content:
                content.seek(first)
                left = last - first + 1
                while left and (data := content.read(min(left, 65536))):
                    self.wfile.write(data)
                    left -= len(data)

    def send_live(self, file):
        try:
            stream = ts.Stream(file.read_bytes())
        except ValueError as error:
            self.send_error(500, str(error))
            return
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command == "HEAD":
            return
        began = time.monotonic()
        for when, packets in stream.parts():
            time.sleep(max(0, began + when - time.monotonic()))
            self.wfile.write(b"".join(packets))


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        error = sys.exception()
        if not isinstance(error, ConnectionError):  # the other side may leave
            super().handle_error(request, client_address)


def main(folder, port):
    Handler.folder = Path(folder).resolve()
    Server(("", int(port)), Handler).serve_forever()


if __name__ == "__main__":
    main(*sys.argv[1:])
