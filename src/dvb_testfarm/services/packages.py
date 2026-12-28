# SPDX-License-Identifier: GPL-2.0-or-later
"""Make packages (ipk) and the list that opkg reads, for the service `packages`."""

import gzip
import hashlib
import io
import re
import tarfile
from pathlib import Path

from ..outcome import NoResult
from ..own_plugin import parts_of, read_tar

NAME = re.compile(r"[a-z0-9][a-z0-9+.-]+")


def archive(files):
    """Return a compressed tar file with {path: bytes, or (bytes, mode)}."""
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode="w", format=tarfile.GNU_FORMAT) as tar:
        folders = set()
        for path, content in sorted(files.items()):
            data, mode = content if isinstance(content, tuple) else (content, 0o644)
            parts = path.strip("/").split("/")
            for depth in range(1, len(parts)):
                folder = "./" + "/".join(parts[:depth])
                if folder not in folders:
                    folders.add(folder)
                    member = tarfile.TarInfo(folder)
                    member.type, member.mode = tarfile.DIRTYPE, 0o755
                    tar.addfile(member)
            member = tarfile.TarInfo("./" + "/".join(parts))
            member.size, member.mode = len(data), mode
            tar.addfile(member, io.BytesIO(data))
    return gzip.compress(result.getvalue(), mtime=0)


def ar(members):
    """Return an ar archive, the outer layer of a package."""
    result = b"!<arch>\n"
    for name, data in members.items():
        result += f"{name:<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(data):<10}`\n".encode()
        result += data + b"\n" * (len(data) % 2)
    return result


class Package:
    """One package. `scripts` can hold preinst, postinst, prerm and postrm."""

    def __init__(self, name, version, files, *, architecture="all", scripts=None, **fields):
        if not NAME.fullmatch(name):
            raise ValueError(f"not a name for a package: {name}")
        self.fields = {
            "Package": name,
            "Version": version,
            "Architecture": architecture,
            "Maintainer": "dvb-testfarm",
            "Description": f"{name}, made for a test",
            **{field.replace("_", "-").title(): text for field, text in fields.items()},
        }
        control = {"control": self._text(self.fields).encode()}
        for script, text in (scripts or {}).items():
            control[script] = text.encode(), 0o755
        self.data = ar(
            {
                "debian-binary": b"2.0\n",
                "control.tar.gz": archive(control),
                "data.tar.gz": archive(files),
            }
        )
        self.file = f"{name}_{version.replace(':', '%3a')}_{architecture}.ipk"
        self.control = self._text(self.fields)

    @classmethod
    def read(cls, path):
        """Return the package in an .ipk file that is there already."""
        path = Path(path)
        package = cls.__new__(cls)
        package.file, package.data = path.name, path.read_bytes()
        try:
            parts = parts_of(package.data, path.name)
            name = next(name for name in parts if name.startswith("control.tar"))
            content = read_tar(parts[name], path.name)["control"][1]
        except (NoResult, StopIteration, KeyError):
            raise ValueError(f"not a package that can be read: {path.name}") from None
        package.control = content.decode().strip() + "\n"
        return package

    @staticmethod
    def _text(fields):
        return "".join(f"{name}: {value}\n" for name, value in fields.items())

    def entry(self):
        """Return what the list of packages says about this one."""
        about = {
            "Filename": self.file,
            "Size": len(self.data),
            "MD5Sum": hashlib.md5(self.data, usedforsecurity=False).hexdigest(),
            "SHA256sum": hashlib.sha256(self.data).hexdigest(),
        }
        return self.control + self._text(about)


def feed(*packages):
    """Return the files of a package source, for `services.start("packages", files=...)`.

    Each is a Package, or the path of an .ipk file.
    """
    packages = [one if isinstance(one, Package) else Package.read(one) for one in packages]
    text = "\n".join(package.entry() for package in packages).encode()
    return {
        "Packages": text,
        "Packages.gz": gzip.compress(text, mtime=0),
        **{package.file: package.data for package in packages},
    }
