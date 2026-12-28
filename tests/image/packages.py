# SPDX-License-Identifier: GPL-2.0-or-later
"""Make small packages for opkg, and a folder with packages to update from."""

import gzip
import hashlib
import io
import tarfile

# What enigma2 writes in its settings at every start.
COUNTERS = (b"config.misc.startCounter=", b"config.misc.nextWakeup=")
ROOT = "/usr/lib/enigma2/python/Plugins/Extensions/Example"
PLUGIN = """
from Plugins.Plugin import PluginDescriptor

def Plugins(**kwargs):
    return PluginDescriptor(
        name="Example VERSION", where=PluginDescriptor.WHERE_PLUGINMENU, fnc=lambda **kwargs: None
    )
"""


def lasting(settings):
    """Return the lines of a settings file without those that change at every start."""
    return [line for line in settings.splitlines() if not line.startswith(COUNTERS)]


def archive(files, time=0):
    """Return a tar.gz with {path: (content, mode)}, owned by root and made at `time`."""
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode="w:gz") as tar:
        for path, (content, mode) in files.items():
            member = tarfile.TarInfo(f"./{path.lstrip('/')}")
            member.size, member.mode, member.mtime = len(content), mode, time
            member.uname = member.gname = "root"
            tar.addfile(member, io.BytesIO(content))
    return result.getvalue()


def ipk(control, files, scripts, time):
    parts = {
        "debian-binary": b"2.0\n",
        "control.tar.gz": archive(
            {"control": (control.encode(), 0o644)}
            | {name: (text.encode(), 0o755) for name, text in scripts.items()}
        ),
        "data.tar.gz": archive(
            {path: (text.encode(), 0o644) for path, text in files.items()}, time
        ),
    }
    result = b"!<arch>\n"
    for name, content in parts.items():
        result += f"{name:<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(content):<10}`\n".encode()
        result += content + b"\n" * (len(content) % 2)
    return result


def example(version, clean=True):
    """Return (control, content) of a plugin. It removes what enigma2 adds to it, or not."""
    control = (
        "Package: enigma2-plugin-extensions-example\n"
        f"Version: {version}\n"
        "Architecture: all\n"
        "Maintainer: nobody <nobody@example.com>\n"
        "Description: An example\n"
    )
    files = {f"{ROOT}/__init__.py": "", f"{ROOT}/plugin.py": PLUGIN.replace("VERSION", version)}
    scripts = {"postrm": f'#!/bin/sh\n[ "$1" = upgrade ] || rm -rf {ROOT}\n'} if clean else {}
    # Python keeps the old version if the new one has the same size and time.
    return control, ipk(control, files, scripts, time=1_700_000_000 + int(version))


def index(name, control, content):
    """Return the list of a feed with one package, as Packages.gz."""
    digest = hashlib.sha256(content).hexdigest()
    text = f"{control}Filename: {name}\nSize: {len(content)}\nSHA256sum: {digest}\n\n"
    return gzip.compress(text.encode())
