# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare two pictures, pixel by pixel. docs/compare.md explains it.

It needs Pillow: pip install Pillow.
"""

import io
from dataclasses import dataclass

from .report import evidence

MARK = (255, 0, 200, 255)  # hardly any skin has this color
FADED = 0.35  # how much is left of what did not change


@dataclass(frozen=True)
class Difference:
    """What differs between two pictures."""

    count: int  # pixels
    total: int  # pixels that were compared
    largest: int  # difference in one color, or in the transparency, of 255
    part: tuple | None  # x, y, width, height of the area with every difference
    picture: bytes  # a PNG: the second picture faded, with every difference marked

    def __bool__(self):
        return self.count > 0

    def __str__(self):
        if not self:
            return f"all {self.total} pixels are the same"
        x, y, width, height = self.part
        return (
            f"{self.count} of {self.total} pixels differ ({self.count / self.total:.2%}),"
            f" by at most {self.largest} of 255, in an area of {width}x{height} at {x},{y}"
        )


def load(data):
    try:
        from PIL import Image
    except ImportError:
        raise RuntimeError("comparing pictures needs Pillow: pip install Pillow") from None
    return Image.open(io.BytesIO(data)).convert("RGBA")


def png(picture):
    data = io.BytesIO()
    picture.save(data, "png")
    return data.getvalue()


def corners(area, size):
    """Return an area (x, y, width, height) as Pillow wants it. It must be in the picture."""
    x, y, width, height = area
    if x < 0 or y < 0 or width < 1 or height < 1 or x + width > size[0] or y + height > size[1]:
        raise ValueError(f"the area {tuple(area)} is not inside a picture of {size[0]}x{size[1]}")
    return x, y, x + width, y + height


def crop(data, area):
    """Return a part of a picture, as a PNG. `area` is x, y, width, height."""
    picture = load(data)
    return png(picture.crop(corners(area, picture.size)))


def compare(before, after, area=None, ignore=(), tolerance=0):
    """Compare two pictures, the bytes of a PNG or a JPEG, and return the `Difference`.

    `area` is the only part to look at and `ignore` a list of parts to leave out,
    such as a clock; both as x, y, width, height. A pixel differs when a color or
    the transparency differs by more than `tolerance`, of 255.
    """
    before, after = load(before), load(after)
    from PIL import Image, ImageChops

    if before.size != after.size:
        raise ValueError(
            "pictures of different sizes: {}x{} and {}x{}".format(*before.size, *after.size)
        )
    looked_at = Image.new("L", after.size, 0 if area else 255)
    if area:
        looked_at.paste(255, corners(area, after.size))
    for part in ignore:
        looked_at.paste(0, corners(part, after.size))

    # The largest difference of every pixel, as one grey picture.
    largest, *others = ImageChops.difference(before, after).split()
    for band in others:
        largest = ImageChops.lighter(largest, band)
    largest = ImageChops.multiply(largest, looked_at)
    changed = largest.point([255 if value > tolerance else 0 for value in range(256)])

    faded = Image.blend(Image.new("RGB", after.size, "white"), after.convert("RGB"), FADED)
    faded.paste(MARK[:3], mask=changed)
    part = changed.getbbox()
    return Difference(
        count=changed.histogram()[255],
        total=looked_at.histogram()[255],
        largest=largest.getextrema()[1] if part else 0,
        part=(part[0], part[1], part[2] - part[0], part[3] - part[1]) if part else None,
        picture=png(faded),
    )


def show(name, before, after, difference=None):
    """Put both pictures and the difference next to each other in the report."""
    if difference is None:
        difference = compare(before, after)
    evidence.pictures(
        f"{name}: {difference}",
        {"before": before, "after": after, "difference": difference.picture},
    )
    return difference
