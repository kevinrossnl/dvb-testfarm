# SPDX-License-Identifier: GPL-2.0-or-later
"""Packages and the list that opkg reads."""

import gzip
import hashlib
import io
import tarfile

import pytest

from dvb_testfarm.services.packages import Package, ar, archive, feed


def members(data):
    """Take an ar archive apart, by its own rules."""
    assert data.startswith(b"!<arch>\n")
    found, at = {}, 8
    while at < len(data):
        header = data[at : at + 60]
        assert header.endswith(b"`\n")
        size = int(header[48:58])
        found[header[:16].decode().strip()] = data[at + 60 : at + 60 + size]
        at += 60 + size + size % 2
    return found


def content(data):
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        return {
            member.name: archive.extractfile(member).read() for member in archive if member.isfile()
        }


def test_package():
    package = Package(
        "example", "1.0", {"/usr/lib/x": b"text"}, scripts={"postinst": "#!/bin/sh\n"}, depends="a"
    )

    parts = members(package.data)

    assert list(parts) == ["debian-binary", "control.tar.gz", "data.tar.gz"]
    assert content(parts["data.tar.gz"]) == {"./usr/lib/x": b"text"}
    control = content(parts["control.tar.gz"])
    assert control["./postinst"] == b"#!/bin/sh\n"
    assert b"Package: example\nVersion: 1.0\nArchitecture: all\n" in control["./control"]
    assert b"Depends: a\n" in control["./control"]


def test_same_content_same_bytes():
    assert Package("example", "1", {"a": b"1"}).data == Package("example", "1", {"a": b"1"}).data


def test_feed():
    one, two = Package("one", "1", {}), Package("two", "2", {})

    files = feed(one, two)

    assert gzip.decompress(files["Packages.gz"]) == files["Packages"]
    first, second = files["Packages"].decode().split("\n\n")
    assert f"Filename: {one.file}\nSize: {len(one.data)}\n" in first
    assert f"SHA256sum: {hashlib.sha256(files[two.file]).hexdigest()}" in second


def test_feed_with_a_file(tmp_path):
    """A package that something else has built, with a description of more lines."""
    control = b"Package: built\nVersion: 2.0\nDescription: One line\n and another\n\n"
    path = tmp_path / "built_2.0_all.ipk"
    path.write_bytes(
        ar(
            {
                "debian-binary": b"2.0\n",
                "control.tar.gz": archive({"control": control}),
                "data.tar.gz": archive({}),
            }
        )
    )

    files = feed(Package("one", "1", {}), path)

    assert files["built_2.0_all.ipk"] == path.read_bytes()
    _, entry = files["Packages"].decode().split("\n\n")
    assert entry.startswith("Package: built\nVersion: 2.0\nDescription: One line\n and another\nF")
    assert "Filename: built_2.0_all.ipk\n" in entry

    path.write_bytes(b"something else")
    with pytest.raises(ValueError, match="not a package that can be read: built"):
        feed(str(path))


def test_wrong_name():
    with pytest.raises(ValueError):
        Package("Not A Name", "1", {})
