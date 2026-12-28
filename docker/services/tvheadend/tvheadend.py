# SPDX-License-Identifier: GPL-2.0-or-later
"""Starts, stops and asks TVHeadend, inside its container.

Usage: tvheadend.py serve [URL]   the main process: starts TVHeadend, says `ready` or
                                  `failed: why`, and ends when its input is closed, and the
                                  container with it. URL is the description of a SAT>IP server;
                                  without it that is a server in this container, at port 554
       tvheadend.py start         start TVHeadend and wait until it answers
       tvheadend.py stop          stop it in the usual way; harmless when it does not run
       tvheadend.py ask           read [[path, {field: value}], ...] as JSON, make these calls to
                                  its API, and print the answers as JSON
"""

import contextlib
import http.server
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "http://127.0.0.1:9981/api"
PAGE = 8875  # where the description of the SAT>IP server is
CONFIG = Path("/tmp/tvheadend")
LOG = Path("/tmp/tvheadend.log")
SATIP = Path("/tmp/satip-url")
LIMIT = 60


class Refused(Exception):
    """TVHeadend answers that it will not do this."""


def description(address):
    """Return the page with which a SAT>IP server says what it is."""
    return f"""<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0" configId="0">
<specVersion><major>1</major><minor>1</minor></specVersion>
<device>
<deviceType>urn:ses-com:device:SatIPServer:1</deviceType>
<friendlyName>dvb-testfarm</friendlyName>
<manufacturer>dvb-testfarm</manufacturer>
<manufacturerURL>http://{address}</manufacturerURL>
<modelDescription>satip</modelDescription>
<modelName>satip</modelName>
<modelNumber>1</modelNumber>
<modelURL>http://{address}</modelURL>
<serialNumber>1</serialNumber>
<UDN>uuid:00000000-0000-0000-0000-000000000001</UDN>
<satip:X_SATIPCAP xmlns:satip="urn:ses-com:satip">DVBS2-1,DVBT2-1,DVBC2-1</satip:X_SATIPCAP>
</device>
</root>
"""


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        page = description("127.0.0.1").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/xml")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def log_message(self, *words):
        pass


def call(path, fields):
    """Make one call and return the answer. An object goes as JSON, as the web page does."""
    data = urllib.parse.urlencode(
        {
            name: value if isinstance(value, str) else json.dumps(value)
            for name, value in fields.items()
        }
    )
    request = urllib.request.Request(f"{API}/{path}", data.encode())
    try:
        with urllib.request.urlopen(request, timeout=LIMIT) as answer:
            text = answer.read()
    except urllib.error.HTTPError as error:
        raise Refused(f"{path}: {error.code} {error.reason}") from None
    return json.loads(text) if text else {}


def running():
    """Return the processes of TVHeadend that did not end."""
    found = []
    for folder in Path("/proc").glob("[0-9]*"):
        with contextlib.suppress(OSError):
            name, _, rest = (folder / "stat").read_text().partition("(")[2].rpartition(")")
            if name.startswith("tvh") and rest.split()[0] != "Z":
                found.append(int(folder.name))
    return found


def wait(condition, what):
    end = time.monotonic() + LIMIT
    while not condition():
        if time.monotonic() > end:
            raise RuntimeError(f"waited {LIMIT} s for {what}")
        time.sleep(0.05)


def answers():
    try:
        call("serverinfo", {})
    except (OSError, ValueError):
        return False
    return True


def start():
    if running():
        raise RuntimeError("TVHeadend runs already")
    command = [
        *("tvheadend", "--config", str(CONFIG), "--firstrun", "--noacl"),
        *("--adapters", "-1", "--satip_xml", SATIP.read_text(), "--nosyslog", "--debug", "satip"),
        "--stderr",
    ]
    with LOG.open("ab") as log:
        child = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True
        )
    wait(lambda: child.poll() is not None or answers(), "TVHeadend to start")
    if child.poll() is not None:
        lines = LOG.read_text(errors="replace").splitlines()[-5:]
        raise RuntimeError(f"TVHeadend ended with code {child.returncode}: " + " | ".join(lines))


def stop():
    for process in running():
        with contextlib.suppress(ProcessLookupError):
            os.kill(process, signal.SIGTERM)
    wait(lambda: not running(), "TVHeadend to end")


def serve(url=""):
    try:
        if not url:
            page = http.server.ThreadingHTTPServer(("127.0.0.1", PAGE), Page)
            threading.Thread(target=page.serve_forever, daemon=True).start()
            url = f"http://127.0.0.1:{PAGE}/description.xml"
        SATIP.write_text(url)
        start()
    except Exception as error:
        print("failed:", " ".join(str(error).split()), flush=True)
        return
    print("ready", flush=True)
    sys.stdin.buffer.read()


def ask():
    json.dump([call(path, fields) for path, fields in json.load(sys.stdin)], sys.stdout)


def in_container():
    return Path("/.dockerenv").exists()


def main(action, *words):
    if not in_container():
        sys.exit("tvheadend.py belongs in a container")  # `stop` ends every one it can see
    try:
        {"serve": serve, "start": start, "stop": stop, "ask": ask}[action](*words)
    except (Refused, RuntimeError) as error:
        sys.exit(str(error))
    except OSError as error:
        sys.exit(f"TVHeadend does not answer: {error}")


if __name__ == "__main__":
    main(*sys.argv[1:])
