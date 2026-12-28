# SPDX-License-Identifier: GPL-2.0-or-later
"""An update from a feed of our own, without an image."""

import hashlib
from types import SimpleNamespace

import pytest
from packages import example

from dvb_testfarm import feed
from dvb_testfarm.outcome import NoResult


def test_index():
    control, content = example("2")

    listed = feed.index({"example.ipk": content}).decode()

    assert listed.startswith(control)
    assert f"\nFilename: example.ipk\nSize: {len(content)}\nMD5Sum: " in listed
    assert f"\nSHA256sum: {hashlib.sha256(content).hexdigest()}\n" in listed


@pytest.mark.parametrize("content", [b"", b"!<arch>\n", b"PK\3\4"])
def test_what_is_not_a_package(content):
    with pytest.raises(ValueError, match="not a package for opkg"):
        feed.index({"example.ipk": content})


class Dut:
    """An image with one package. `opkg upgrade` changes that and a file."""

    def __init__(self, fail=None):
        self.fail = fail
        self.package, self.changed = "1", {}
        self.written = {}

    def run(self, words, timeout=30):
        if words[0] == "opkg" and self.fail in words:
            return SimpleNamespace(code=255, stdout="", stderr="the reason")
        if "upgrade" in words:
            self.package, self.changed = "2", {"/new": "x", "/old": "2", "/tmp/passing": "x"}
        text = f"example - {self.package}\n" if "list-installed" in words else "arch all 1\n"
        return SimpleNamespace(code=0, stdout=text, stderr="")

    def write(self, path, data):
        self.written[path] = data

    def files(self):
        return {"/old": "1", "/same": "1", **self.changed}


def test_what_an_update_changed():
    dut = Dut()

    found = feed.update(dut, example("2")[1])

    assert found.packages == {"example": ("1", "2")}
    assert found.files == {"/new": (None, "x"), "/old": ("1", "2")}
    assert "  example: 1 -> 2\nnew files: 1\n  /new\nremoved files: 0\n" in str(found)
    assert b"\nsrc/gz dvb-testfarm file:///tmp/" in dut.written[feed.CONFIG]


@pytest.mark.parametrize("command", ["update", "upgrade"])
def test_an_update_that_opkg_refuses(command):
    with pytest.raises(feed.UpdateError, match=f"{command} failed:\nthe reason"):
        feed.update(Dut(fail=command), example("2")[1])
    assert not issubclass(feed.UpdateError, NoResult)  # the update is what is tested
