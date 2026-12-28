# SPDX-License-Identifier: GPL-2.0-or-later
"""The service `https`: sites with their real names, that only the device under test sees."""

import json
import re

import pytest

from ..places.pc import trouble
from . import Service
from .container import INSIDE

HOST = re.compile(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*")
CUT_OFF, SILENT = WAYS = ("cut off", "silent")

# Runs on the device. It adds the names, and the certificate at every place where a
# program looks for those it may trust: OpenSSL, curl, and `requests` with its own list.
TRUST = r"""
import importlib.util, os, pathlib, ssl, sys

certificate, number, *names = sys.argv[1:]
with open("/etc/hosts", "a") as hosts:
    hosts.write("".join(f"127.0.0.1 {name}\n" for name in names))

paths = ssl.get_default_verify_paths()
lists = {"/etc/ssl/certs/ca-certificates.crt", paths.openssl_cafile}
found = importlib.util.find_spec("certifi")
if found and found.origin:
    lists.add(os.path.join(os.path.dirname(found.origin), "cacert.pem"))
for path in {os.path.realpath(path) for path in lists}:
    if os.path.exists(path):
        with open(path, "a") as file:
            file.write("\n" + certificate)
for folder in {os.path.realpath(path) for path in ("/etc/ssl/certs", paths.openssl_capath)}:
    pathlib.Path(folder).mkdir(parents=True, exist_ok=True)
    free = next(n for n in range(100) if not os.path.lexists(f"{folder}/{number}.{n}"))
    pathlib.Path(folder, f"{number}.{free}").write_text(certificate)
"""


class Https(Service):
    """The sites. An address is written without https://: raw.example.com/list.xml."""

    @staticmethod
    def check_start(files, beside):
        for path in files or ():
            name = path.partition("/")[0]
            if not HOST.fullmatch(name):
                raise ValueError(
                    f"not the name of a site: {name}; write an address without https://,"
                    " such as raw.example.com/list.xml"
                )
        # The names and the certificate must reach nothing but a container.
        if getattr(beside, "receiver", False):
            pytest.skip("the service https changes what a device trusts, so not on a receiver")
        if not getattr(beside, "container", None):
            raise ValueError("the service https needs beside=dut, a device in a container")

    def ready(self, beside, files):
        self.sites = sorted({path.partition("/")[0] for path in files})
        self._faults, self._count = {}, 0
        certificate, number = (
            self.container.execute(["cat", f"{INSIDE}/keys/authority.{end}"]).stdout.decode()
            for end in ("pem", "hash")
        )
        done = beside.run(["python3", "-c", TRUST, certificate, number, *self.sites])
        if done.code:
            raise trouble(f"the device does not take the certificate: {last_line(done.stderr)}")

    @property
    def url(self):
        return f"https://{self.sites[0]}"

    def fail(self, address, how=CUT_OFF, times=None):
        """Let an address go wrong from now on, and everything below it.

        how     "cut off": half of the file, and then the connection is closed
                "silent": half of the file, and then nothing any more
                a number from 400 to 599: this status, such as 500 or 429
        times   how often; then it is well again. Without it: until `repair`
        """
        address = self._address(address)
        if how not in WAYS and not (isinstance(how, int) and 400 <= how <= 599):
            raise ValueError(f"how must be one of {', '.join(WAYS)}, or a status from 400 to 599")
        self._count += 1
        self._faults[address] = {"how": how, "times": times, "id": self._count}
        self._write()

    def repair(self, address=None):
        """Let an address work again; without one, all of them."""
        if address is None:
            self._faults.clear()
        elif self._faults.pop(self._address(address), None) is None:
            raise ValueError(f"nothing is wrong with {address}")
        self._write()

    def _address(self, text):
        address = text.removeprefix("https://").rstrip("/")
        if address.partition("/")[0] not in self.sites:
            raise ValueError(f"{address} is not on one of the sites: {', '.join(self.sites)}")
        return address

    def _write(self):
        path = f"{INSIDE}/faults.json"
        command = ["sh", "-c", 'cat >"$1.new" && mv "$1.new" "$1"', "sh", path]
        done = self.container.execute(command, input=json.dumps(self._faults).encode())
        if done.returncode:
            raise trouble(f"the service https: {last_line(done.stderr.decode())}")


def last_line(text):
    return (text.strip().splitlines() or [""])[-1]
