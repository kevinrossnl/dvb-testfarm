# SPDX-License-Identifier: GPL-2.0-or-later
"""A web server with https, under the names of real sites, that fails when a test says so.

The first folder of a file is the name of the site: `files/raw.example.com/a/list`
is https://raw.example.com/a/list. `faults.json` says what goes wrong, by address:

    {"raw.example.com/a/list": {"how": "cut off", "times": 2, "id": 1}}

An address stands for everything below it as well. The longest one that fits counts.
`times` is how often it goes wrong; null is always.
"""

import contextlib
import json
import select
import ssl
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import unquote, urlsplit

import web

PORT = 443
HERE = Path(__file__).resolve().parent
FAULTS = HERE / "faults.json"
KEYS = HERE / "keys"
COUNTS = HERE / "counts.json"  # in a file, so that a server that comes back knows them
DAYS = "36500"


def prepare(options, files):
    make_certificates(sorted(path.name for path in files.iterdir()), KEYS)
    return [sys.executable, "-u", __file__, str(files), str(PORT), str(KEYS)]


CONFIG = """
[req]
distinguished_name = name
[name]
[authority]
basicConstraints = critical,CA:TRUE
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
[site]
basicConstraints = critical,CA:FALSE
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
subjectAltName = {names}
"""


def make_certificates(names, folder):
    """Make an authority, and a certificate for these names that it has signed.

    The key of the authority is thrown away, so nobody can sign anything else.
    """

    def openssl(*words):
        done = subprocess.run(["openssl", *words], cwd=folder, capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(f"openssl {words[0]} failed: {done.stderr.strip()}")
        return done.stdout.strip()

    def certificate(part, name, *more):
        openssl(
            *("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", DAYS),
            *("-config", "openssl.cnf", "-extensions", part, "-subj", f"/CN={name}"),
            *("-keyout", f"{part}.key", "-out", f"{part}.pem", *more),
        )

    folder.mkdir(exist_ok=True)
    listed = ",".join(f"DNS:{name}" for name in names)
    (folder / "openssl.cnf").write_text(CONFIG.format(names=listed))
    certificate("authority", "dvb-testfarm, only for this test")
    certificate("site", "dvb-testfarm", "-CA", "authority.pem", "-CAkey", "authority.key")
    (folder / "authority.key").unlink()
    found = openssl("x509", "-noout", "-subject_hash", "-in", "authority.pem")
    (folder / "authority.hash").write_text(found)


class Handler(web.Handler):
    lock = threading.Lock()

    @property
    def address(self):
        host = self.headers.get("Host", "").partition(":")[0].lower()
        return host + unquote(urlsplit(self.path).path)

    def log_message(self, format, *words):
        address = self.address if hasattr(self, "headers") else self.path
        print(self.command, address, *words[1:2], flush=True)

    def fault(self):
        """Return what goes wrong now, or None."""
        faults = json.loads(FAULTS.read_text()) if FAULTS.exists() else {}
        address = self.address
        fits = [
            name for name in faults if address.rstrip("/") == name or address.startswith(f"{name}/")
        ]
        if not fits:
            return None
        fault = faults[max(fits, key=len)]
        with self.lock:
            counts = json.loads(COUNTS.read_text()) if COUNTS.exists() else {}
            count = counts.get(str(fault["id"]), 0)
            if fault["times"] is not None and count >= fault["times"]:
                return None
            counts[str(fault["id"])] = count + 1
            COUNTS.write_text(json.dumps(counts))
        return fault["how"]

    def do_GET(self):
        self.how = self.fault()
        if isinstance(self.how, int):
            self.send_error(self.how)
            return
        self.path = "/" + self.address
        super().do_GET()

    def send_response(self, code, message=None):
        super().send_response(code, message)
        if code in (429, 503):
            self.send_header("Retry-After", "1")

    def send_file(self, file):
        if self.how is None or self.command == "HEAD":
            super().send_file(file)
            return
        self.close_connection = True
        # As much as was promised, but only the first half of it comes.
        data = file.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(max(1, len(data))))
        self.end_headers()
        self.wfile.write(data[: len(data) // 2])
        self.wfile.flush()
        print(self.how, self.address, flush=True)
        if self.how == "silent":
            select.select([self.connection], [], [])  # until the other side leaves


class Server(web.Server):
    context = None

    def get_request(self):
        connection, address = super().get_request()
        # The handshake comes in the thread of the connection: a slow one blocks nobody.
        return (
            self.context.wrap_socket(connection, server_side=True, do_handshake_on_connect=False),
            address,
        )

    def handle_error(self, request, client_address):
        error = sys.exception()
        if isinstance(error, ssl.SSLEOFError):
            return  # it left, such as run.py that looks whether we answer
        if isinstance(error, ssl.SSLError):
            print(f"no connection: {error.reason}", flush=True)
            return
        super().handle_error(request, client_address)

    def shutdown_request(self, request):
        with contextlib.suppress(OSError):
            super().shutdown_request(request)


def main(folder, port, keys):
    Handler.folder = Path(folder).resolve()
    Server.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    Server.context.load_cert_chain(Path(keys, "site.pem"), Path(keys, "site.key"))
    Server(("", int(port)), Handler).serve_forever()


if __name__ == "__main__":
    main(*sys.argv[1:])
