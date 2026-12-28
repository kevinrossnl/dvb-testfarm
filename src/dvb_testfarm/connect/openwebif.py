# SPDX-License-Identifier: GPL-2.0-or-later
"""Call OpenWebif, the web interface of enigma2, and read what it answers.

The call is made on the device itself, with `dut.run`. So it needs no open port
and no password: OpenWebif trusts the device it runs on. The device needs
Python, and it has that because enigma2 does.
"""

import base64
import json
import re
from dataclasses import dataclass
from urllib.parse import quote, urlencode

START_LIMIT = 60

# What only reads, whatever the arguments are. A name that is not here may change something.
READS = set(
    "about bouquets currenttime deviceinfo epgbouquet epgmulti epgmultichannelnownext"
    " epgnext epgnow epgnownext epgsearch epgservice epgservicenext epgservicenow epgsimilar"
    " epgxmltv event external getallservices getaudiotracks getcurrent getcurrlocation getipv6"
    " getlocations getpid getsatellites getserviceref getservices getsubtitles gettags"
    " mediaplayercurrent moviedetails parentcontrollist pipinfo serviceplayable"
    " servicelistplayable settings statusinfo subservices timerlist tunersignal"
    " vpschannels".split()
)
# These read without arguments, and change something with them.
READS_ALONE = {"movieinfo", "powerstate", "powertimer", "sleeptimer", "vol"}
PAGE = re.compile(r"/(?:api|web)/([a-z0-9]+)/?")

# Runs on the device. OpenWebif starts after enigma2, so wait until it listens.
CALL = """\
import base64, http.client, json, sys, time
port, method, target, timeout, wait = json.loads(sys.argv[1])
end = time.monotonic() + wait
while True:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.connect()
        break
    except ConnectionRefusedError:
        if time.monotonic() >= end:
            sys.exit("nothing listens on port %d" % port)
        time.sleep(0.1)
connection.request(method, target)
answer = connection.getresponse()
print(json.dumps([
    answer.status, answer.getheaders(), base64.b64encode(answer.read()).decode()
]))
"""


class NoAnswer(Exception):
    """OpenWebif gave no answer. An answer that says "error" is an answer."""


@dataclass(frozen=True)
class Answer:
    status: int
    headers: dict  # the names in lower case
    body: bytes

    @property
    def text(self):
        return self.body.decode()

    def json(self):
        return json.loads(self.body)


def only_reads(method, path, arguments=None):
    """Tell whether this request surely changes nothing."""
    path, _, query = path.partition("?")
    page = PAGE.fullmatch(path)
    if method != "GET" or not page:
        return False
    return page[1] in READS or (page[1] in READS_ALONE and not query and not arguments)


class OpenWebif:
    """OpenWebif on a device: `OpenWebif(dut).get("/api/about").json()`.

    In a safe test on a receiver it only does what reads. All else raises PermissionError:
    a GET can change something too, such as standby, a setting or a timer.

    `changes=True` is for dvb-testfarm itself, to put a receiver back as it was.
    """

    def __init__(self, dut, port=80, start_limit=START_LIMIT, changes=False):
        self.dut = dut
        self.port = port
        self.start_limit = start_limit
        self._changes = changes
        self._started = False

    def get(self, path, timeout=30, **arguments):
        return self.call("GET", path, arguments, timeout)

    def post(self, path, timeout=30, **arguments):
        """Send a POST. The arguments go in the address, as the pages of OpenWebif do."""
        return self.call("POST", path, arguments, timeout)

    def call(self, method, path, arguments=None, timeout=30):
        """Send a request and return an Answer.

        The arguments are encoded the way `encodeURIComponent` in a browser does
        it. To send something else, put it in `path` yourself.
        """
        if not self._changes and not only_reads(method, path, arguments):
            self.dut.check_change(f"{method} {path.partition('?')[0]} of OpenWebif")
        return self._send(method, path, arguments, timeout)

    def _send(self, method, path, arguments, timeout):
        target = path
        if arguments:
            target += "?" + urlencode(arguments, quote_via=quote, safe="!'()*")
        wait = 0 if self._started else self.start_limit
        request = json.dumps([self.port, method, target, timeout, wait])
        done = self.dut.run(["python3", "-I", "-c", CALL, request], timeout=timeout + wait + 10)
        if done.code:
            reason = (done.stderr.strip().splitlines() or [f"exit code {done.code}"])[-1]
            raise NoAnswer(f"{method} {target}: {reason}")
        self._started = True
        status, headers, body = json.loads(done.stdout)
        headers = {name.lower(): value for name, value in headers}
        return Answer(status, headers, base64.b64decode(body))
