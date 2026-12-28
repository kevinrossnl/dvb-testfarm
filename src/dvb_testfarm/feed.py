# SPDX-License-Identifier: GPL-2.0-or-later
"""Update an image with packages of your own, and tell what changed. See docs/images.md.

The feed is a folder in the container, so nothing comes from the internet and the
feeds of the image itself are not asked.
"""

import gzip
import hashlib
import io
import json
import lzma
import re
import tarfile
from dataclasses import dataclass
from pathlib import Path

from .report import evidence

FEED = "/tmp/dvb-testfarm-feed"
CONFIG = f"{FEED}/opkg.conf"
OPENERS = {"control.tar.gz": gzip.decompress, "control.tar.xz": lzma.decompress}
# What changes by itself: temporary files, logs, and what opkg remembers of a feed.
PASSING = re.compile(r"/tmp(/.*)?|/var/volatile/.*|/home/root/logs/.*|/var/lib/opkg/lists(/.*)?")

# Make a package of the files of an installed one, with the Python of the image.
REPACK = r"""
import io, json, os, subprocess, sys, tarfile, time

name, version, changes, output = json.loads(sys.argv[1])
info = "/var/lib/opkg/info/" + name + "."
paths = [line.split("\t")[0] for line in open(info + "list").read().splitlines()]
paths = [path for path in paths if os.path.lexists(path) and not os.path.isdir(path)]

def archive(members):
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz", compresslevel=1) as tar:
        for path, source, mode in members:
            if isinstance(source, str):
                tar.add(source, "." + path, recursive=False)
                continue
            member = tarfile.TarInfo("." + path)
            member.size, member.mode, member.mtime = len(source), mode, int(time.time())
            tar.addfile(member, io.BytesIO(source))
    return packed.getvalue()

control = open(info + "control").read().splitlines()
control = ["Version: " + version if line.startswith("Version:") else line for line in control]
about = [("/control", ("\n".join(control).strip() + "\n").encode(), 0o644)]
for part in ("preinst", "postinst", "prerm", "postrm", "conffiles"):
    if os.path.exists(info + part):
        mode = 0o644 if part == "conffiles" else 0o755
        about.append(("/" + part, open(info + part, "rb").read(), mode))
files = [(path, path, 0) for path in paths if path not in changes]
files += [(path, text.encode(), 0o644) for path, text in changes.items()]
with open(output, "wb") as package:
    package.write(b"!<arch>\n")
    for part, data in (
        ("debian-binary", b"2.0\n"),
        ("control.tar.gz", archive(about)),
        ("data.tar.gz", archive(files)),
    ):
        head = "%-16s%-12d%-6d%-6d%-8s%-10d`\n" % (part, 0, 0, 0, "100644", len(data))
        package.write(head.encode() + data + b"\n" * (len(data) % 2))
"""


class UpdateError(Exception):
    """The package manager of the image does not take the update."""


@dataclass(frozen=True)
class Update:
    """What an update changed. None is for what was not there."""

    packages: dict  # {name: (version before, version after)}
    files: dict  # {path: (what it was, what it is)}, as from dut.files()

    def __str__(self):
        lines = [f"packages: {len(self.packages)}"]
        for name, (before, after) in sorted(self.packages.items()):
            lines.append(f"  {name}: {before or 'not installed'} -> {after or 'removed'}")
        for title, chosen in (
            ("new files", [path for path, (before, _) in self.files.items() if before is None]),
            ("removed files", [path for path, (_, after) in self.files.items() if after is None]),
            ("changed files", [path for path, pair in self.files.items() if None not in pair]),
        ):
            lines += [f"{title}: {len(chosen)}", *(f"  {path}" for path in sorted(chosen))]
        return "\n".join(lines) + "\n"


def control_of(package):
    """Return the description of a package, the bytes of an .ipk file."""
    at = 8
    while package.startswith(b"!<arch>\n") and at + 60 <= len(package):
        name = package[at : at + 16].decode("ascii", "replace").strip().rstrip("/")
        size = int(package[at + 48 : at + 58])
        if name in OPENERS:
            data = OPENERS[name](package[at + 60 : at + 60 + size])
            with tarfile.open(fileobj=io.BytesIO(data)) as archive:
                for member in archive:
                    if member.name.removeprefix("./") == "control":
                        return archive.extractfile(member).read().decode().strip() + "\n"
        at += 60 + size + size % 2
    raise ValueError("not a package for opkg, or it is packed in a way that is not known here")


def index(packages):
    """Return the list of a feed, for {file name: content}."""
    parts = [
        f"{control_of(content)}Filename: {name}\nSize: {len(content)}\n"
        # The opkg of OpenPLi only knows the first one.
        f"MD5Sum: {hashlib.md5(content).hexdigest()}\n"
        f"SHA256sum: {hashlib.sha256(content).hexdigest()}\n"
        for name, content in packages.items()
    ]
    return "\n".join(parts).encode()


def installed(dut):
    """Return {package: version}."""
    lines = opkg(dut, "list-installed").splitlines()
    return dict(line.split(" - ")[:2] for line in lines if " - " in line)


def opkg(dut, *words, timeout=600):
    done = dut.run(["opkg", *words], timeout=timeout)
    if done.code:
        raise UpdateError(f"opkg {' '.join(words)} failed:\n{done.stdout}{done.stderr}".rstrip())
    return done.stdout


def difference(before, after):
    return {
        name: (before.get(name), after.get(name))
        for name in sorted(before.keys() | after.keys())
        if before.get(name) != after.get(name)
    }


def repack(dut, name, version, changes=None, timeout=600):
    """Return an installed package as an .ipk file with another version.

    `changes` holds files of text that are new or different: {path: text}. This is
    how to try a change of your own as an update.
    """
    path = f"/tmp/{name}-{version}.ipk"
    words = json.dumps([name, version, changes or {}, path])
    done = dut.run(["python3", "-B", "-c", REPACK, words], timeout=timeout)
    if done.code:
        raise UpdateError(f"cannot make a package of {name}:\n{done.stderr}".rstrip())
    data = dut.read(path)
    dut.run(["rm", path])
    return data


def update(dut, *packages, timeout=600):
    """Offer these packages in a feed, and let opkg update everything that is older.

    A package is a path, or the bytes of an .ipk file. Return the Update; it is in
    the report too. enigma2 keeps running, so restart it after this.
    """
    files = {
        f"{number}.ipk": package if isinstance(package, bytes) else Path(package).read_bytes()
        for number, package in enumerate(packages)
    }
    listed = index(files)
    # An image finishes the packages it came with at its first start.
    opkg(dut, "configure", timeout=timeout)
    packages_before, files_before = installed(dut), dut.files()
    dut.run(["mkdir", "-p", FEED])
    for name, content in files.items():
        dut.write(f"{FEED}/{name}", content)
    dut.write(f"{FEED}/Packages.gz", gzip.compress(listed))
    config = dut.run(["sh", "-c", "cat /etc/opkg/arch.conf /etc/opkg/opkg.conf"]).stdout
    # The list goes in the feed too: the image itself keeps its own feeds.
    config = re.sub(r"^option\s+lists_dir\s.*$", "", config, flags=re.MULTILINE)
    config += f"\nsrc/gz dvb-testfarm file://{FEED}\noption lists_dir {FEED}/lists\n"
    dut.write(CONFIG, config.encode())
    opkg(dut, "-f", CONFIG, "update", timeout=timeout)
    opkg(dut, "-f", CONFIG, "upgrade", timeout=timeout)
    changed = difference(files_before, dut.files())
    found = Update(
        difference(packages_before, installed(dut)),
        {path: pair for path, pair in changed.items() if not PASSING.fullmatch(path)},
    )
    dut.run(["rm", "-rf", FEED])
    evidence.log("what the update changed", str(found))
    return found
