# SPDX-License-Identifier: GPL-2.0-or-later
"""Hand evidence to the report. A test can do that, and so can a place.

    from dvb_testfarm.report import evidence

    evidence.picture("the menu", dut.screenshot())

Everything belongs to the test that runs at that moment, from its first fixture
to the last step after it. Without a report nothing is kept, so there is no need
to ask first. A mistake in a call shows either way.

Registered secrets are hidden in all texts. Of a picture only the pixels are
kept. What is *visible* in a picture cannot be checked, so the public version of
the report has no pictures.
"""

import math
import struct

from ..secrets import HIDDEN

PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"
# What a viewer needs to show the pixels. Other parts can hold texts.
PNG_PARTS = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"sBIT"}


class Recorder:
    """What the current test has handed over."""

    def __init__(self):
        self.found = None  # a list while a test runs and there will be a report

    def begin(self):
        self.found = []

    def end(self):
        found, self.found = self.found, None
        return found or []

    def add(self, kind, **parts):
        if self.found is not None:
            self.found.append({"is": kind, **parts})


RECORDER = Recorder()


def step(text):
    """Say what the test does, as a step that a person can do by hand."""
    RECORDER.add("step", text=words(text, "a step"))


def log(name, text):
    """Add a log. The logs a place returns from `logs` are added already."""
    RECORDER.add("log", name=words(name, "a name"), text=words(text, "a log", empty=True))


def compare(name, before, after):
    """Add two texts; the report shows the lines that differ."""
    RECORDER.add(
        "comparison",
        name=words(name, "a name"),
        before=words(before, "a text", empty=True),
        after=words(after, "a text", empty=True),
    )


def measure(name, *, before, after, unit):
    """Add the values measured before and after a change, one or more of each."""
    RECORDER.add(
        "measurement",
        name=words(name, "a name"),
        before=numbers(before),
        after=numbers(after),
        unit=words(unit, "a unit"),
    )


def picture(name, data):
    """Add one picture: the bytes of a PNG or a JPEG."""
    pictures(name, {"": data})


def pictures(name, parts):
    """Add pictures that belong together, next to each other, by label.

    Such as {"before": data, "after": data, "difference": data}.
    """
    if not parts:
        raise ValueError("there are no pictures")
    kept = []
    for label, data in parts.items():
        kind, data = pixels(data)
        kept.append({"label": words(label, "a label", empty=True), "type": kind, "data": data})
    RECORDER.add("pictures", name=words(name, "a name"), parts=kept)


def words(text, what, empty=False):
    if not isinstance(text, str):
        raise TypeError(f"{what} must be text")
    if not empty and not text.strip():
        raise ValueError(f"{what} is empty")
    return HIDDEN.clean(text)


def numbers(values):
    values = list(values)
    if not values:
        raise ValueError("a measurement needs at least one value before and one after")
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError("a measured value must be a number")
        if not math.isfinite(value):
            raise ValueError("a measured value must be a finite number")
    return values


def pixels(data):
    """Return the type of a picture, and the picture without anything but its pixels."""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("a picture must be bytes")
    data = bytes(data)
    try:
        if data.startswith(PNG):
            return "image/png", plain_png(data)
        if data.startswith(JPEG):
            return "image/jpeg", plain_jpeg(data)
    except (IndexError, struct.error):
        raise ValueError("the picture is not complete") from None
    raise ValueError("a picture must be a PNG or a JPEG")


def plain_png(data):
    kept, position = [PNG], len(PNG)
    while True:
        (size,) = struct.unpack_from(">I", data, position)
        kind, end = data[position + 4 : position + 8], position + 12 + size
        if end > len(data):
            raise IndexError
        if kind in PNG_PARTS:
            kept.append(data[position:end])
        if kind == b"IEND":
            return b"".join(kept)
        position = end


def plain_jpeg(data):
    kept, position = [data[:2]], 2
    while True:
        if data[position] != 0xFF:
            raise IndexError
        marker = data[position + 1]
        if marker == 0xD9:  # the end
            return b"".join([*kept, data[position : position + 2]])
        (size,) = struct.unpack_from(">H", data, position + 2)
        end = position + 2 + size
        if marker == 0xDA:  # pixels follow, up to the next marker
            while not (data[end] == 0xFF and data[end + 1] not in (0, *range(0xD0, 0xD8))):
                end += 1
        # APP14 tells how the colours are stored. Other APP parts and comments are texts.
        if marker == 0xEE or not (0xE0 <= marker <= 0xEF or marker == 0xFE):
            kept.append(data[position:end])
        position = end
