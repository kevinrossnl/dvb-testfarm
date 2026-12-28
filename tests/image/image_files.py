# SPDX-License-Identifier: GPL-2.0-or-later
"""Files that look like the image of a receiver."""

import io
import tarfile

BEFORE, AFTER = "1" * 40, "2" * 40
INFO = """distro='example'
imageversion='1.2'
imagebuild='20260102'
model='example4k'
python='3.13'
"""


def program(machine):
    """Return the start of a program for this processor."""
    return b"\x7fELF\x01\x01\x01" + bytes(11) + machine.to_bytes(2, "little") + bytes(32)


def root_file_system(machine=40, compression="bz2", info=INFO):
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode=f"w:{compression}") as archive:
        for path, content in (
            ("./etc/issue", b"example"),
            ("./bin/tool", program(machine)),
            ("./usr/lib/enigma.info", info.encode()),
        ):
            member = tarfile.TarInfo(path)
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return result.getvalue()
