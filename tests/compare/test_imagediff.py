# SPDX-License-Identifier: GPL-2.0-or-later
"""Pictures are compared to the pixel."""

import io

import pytest
from PIL import Image

from dvb_testfarm import imagediff
from dvb_testfarm.report import evidence

WHITE, BLACK = (255, 255, 255, 255), (0, 0, 0, 255)


def picture(*pixels, size=(8, 4), color=(10, 20, 30, 255), kind="png"):
    """Return a picture of one color, with other pixels as (x, y, color)."""
    image = Image.new("RGBA", size, color)
    for x, y, other in pixels:
        image.putpixel((x, y), other)
    data = io.BytesIO()
    image.save(data, kind)
    return data.getvalue()


def test_the_same():
    found = imagediff.compare(picture(), picture())

    assert not found
    assert (found.count, found.total, found.largest, found.part) == (0, 32, 0, None)
    assert str(found) == "all 32 pixels are the same"


def test_one_pixel_by_one_step():
    found = imagediff.compare(picture(), picture((5, 2, (10, 21, 30, 255))))

    assert found
    assert (found.count, found.largest, found.part) == (1, 1, (5, 2, 1, 1))
    assert "1 of 32 pixels differ (3.12%), by at most 1 of 255" in str(found)


def test_only_the_transparency_differs():
    found = imagediff.compare(picture(), picture((0, 0, (10, 20, 30, 100))))

    assert (found.count, found.largest) == (1, 155)


def test_the_difference_is_visible():
    found = imagediff.compare(picture(), picture((1, 1, WHITE), (6, 3, BLACK)))
    shown = Image.open(io.BytesIO(found.picture)).convert("RGBA")

    marked = [
        (x, y) for y in range(4) for x in range(8) if shown.getpixel((x, y)) == imagediff.MARK
    ]
    assert marked == [(1, 1), (6, 3)]
    assert found.part == (1, 1, 6, 3)


@pytest.mark.parametrize(("tolerance", "count"), [(0, 2), (4, 2), (5, 1), (9, 1), (10, 0)])
def test_tolerance(tolerance, count):
    after = picture((0, 0, (15, 20, 30, 255)), (1, 0, (10, 20, 40, 255)))

    assert imagediff.compare(picture(), after, tolerance=tolerance).count == count


def test_one_area_and_parts_to_ignore():
    after = picture((0, 0, WHITE), (4, 1, WHITE), (7, 3, WHITE))

    found = imagediff.compare(picture(), after, area=(4, 1, 4, 3))
    assert (found.count, found.total) == (2, 12)
    found = imagediff.compare(picture(), after, area=(4, 1, 4, 3), ignore=[(7, 3, 1, 1)])
    assert (found.count, found.total) == (1, 11)


@pytest.mark.parametrize("area", [(0, 0, 9, 1), (-1, 0, 2, 2), (0, 0, 0, 1), (0, 4, 1, 1)])
def test_an_area_outside_the_picture_is_a_mistake(area):
    with pytest.raises(ValueError, match="is not inside a picture of 8x4"):
        imagediff.compare(picture(), picture(), area=area)


def test_other_sizes_are_not_compared():
    with pytest.raises(ValueError, match="different sizes: 8x4 and 4x4"):
        imagediff.compare(picture(), picture(size=(4, 4)))


def test_crop():
    part = imagediff.crop(picture((5, 2, WHITE)), (5, 2, 2, 1))

    assert not imagediff.compare(part, picture((0, 0, WHITE), size=(2, 1)))


def test_show(monkeypatch):
    shown = []
    monkeypatch.setattr(evidence, "pictures", lambda name, parts: shown.append((name, parts)))
    before, after = picture(), picture((0, 0, WHITE))

    found = imagediff.show("the menu", before, after)

    ((name, parts),) = shown
    assert name.startswith("the menu: 1 of 32 pixels differ")
    assert parts == {"before": before, "after": after, "difference": found.picture}


def test_without_pillow(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "PIL", None)

    with pytest.raises(RuntimeError, match=r"pip install Pillow"):
        imagediff.compare(b"", b"")
