# SPDX-License-Identifier: GPL-2.0-or-later
"""What a program prints, read while it goes on printing."""

import os


def whole(file):
    """Return all that is in the file now, without moving the place where the program writes.

    The program got this file as its output, so it shares its position with us. After
    `file.seek(0)` it would write its next line over the first one.
    """
    parts, place = [], 0
    while part := os.pread(file.fileno(), 1 << 20, place):
        parts.append(part)
        place += len(part)
    return b"".join(parts)
