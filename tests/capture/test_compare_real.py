# SPDX-License-Identifier: GPL-2.0-or-later
"""The real picture next to the screenshot: other size, colors, border, noise."""

import pytest

from dvb_testfarm.modules.capture import Fit, compare, find_fit

from . import pictures as made

SMALL = (1280, 720)  # enigma2 draws this size, and sends 1920x1080
MENU = made.menu()
SCREENSHOT = made.png(made.menu(size=SMALL))
AREAS = {
    name: tuple(round(value * 2 / 3) for value in area) for name, area in made.MENU_AREAS.items()
}


def levels(picture, change):
    return picture.point([round(min(max(change(level), 0), 255)) for level in range(256)] * 3)


def with_border(picture, left, top, right, bottom):
    width, height = picture.size
    result = made.even(0, picture.size)
    inside = picture.resize((width - left - right, height - top - bottom), made.Image.LANCZOS)
    result.paste(inside, (left, top))
    return result


def cut_off(picture, x, y):
    width, height = picture.size
    part = picture.crop((x, y, width - x, height - y))
    return part.resize(picture.size, made.Image.BICUBIC)


SENT = {
    "as it is": MENU,
    "noise": made.noisy(MENU, 5),
    "16-235": levels(MENU, lambda level: 16 + level * 219 / 255),
    "too much contrast": levels(MENU, lambda level: (level - 16) * 255 / 219),
    "darker": made.brighter(MENU, 0.85),
    "smaller": made.menu(size=SMALL),
}


@pytest.mark.parametrize("quality", [90, 50])
@pytest.mark.parametrize("name", SENT)
def test_the_same(name, quality):
    data = made.jpeg(SENT[name], quality)

    assert not (found := compare(data, SCREENSHOT, AREAS)), found
    assert not (found := compare(data, SCREENSHOT)), found


def test_another_line_is_chosen():
    found = compare(made.jpeg(made.menu(chosen=3), 60), SCREENSHOT, AREAS)

    assert found.different == ["list"]
    assert "list: different" in str(found) and "title: the same" in str(found)
    assert found.picture.startswith(b"\x89PNG")
    assert "PNG" not in repr(found)


def test_one_digit_of_a_clock():
    found = compare(made.jpeg(made.menu(clock="12:35"), 60), SCREENSHOT)

    assert found
    assert found.areas["all"].count < 30


def test_something_else():
    found = compare(made.jpeg(made.film()), SCREENSHOT, AREAS)

    assert found.different == list(AREAS)


@pytest.mark.parametrize(
    "name, text",
    [
        ("as it is", "as sent"),
        ("16-235", "the range 16-235 shown as 0-255"),
        ("too much contrast", "the range 0-255 taken for 16-235"),
    ],
)
def test_it_says_how_the_colors_came_over(name, text):
    assert str(compare(made.jpeg(SENT[name]), SCREENSHOT)).endswith(text)


@pytest.mark.parametrize(
    "change",
    [
        lambda picture: levels(picture, lambda level: 255 - level),
        lambda picture: levels(picture, lambda level: level * 0.4),
        lambda picture: made.Image.merge("RGB", picture.split()[::-1]),  # red and blue swapped
    ],
    ids=["negative", "dark", "swapped"],
)
def test_wrong_colors_are_not_corrected(change):
    assert compare(made.jpeg(change(MENU)), SCREENSHOT)


@pytest.mark.parametrize(
    "real",
    [
        with_border(MENU, 40, 22, 40, 22),
        with_border(MENU, 60, 20, 10, 35),
        cut_off(MENU, 48, 27),
        cut_off(MENU, 30, 17),
    ],
    ids=["border", "crooked border", "cut off", "cut off a little"],
)
def test_find_the_border(real):
    data = made.jpeg(real, 60)

    assert compare(data, SCREENSHOT)
    fit = find_fit(data, SCREENSHOT)
    assert not (found := compare(data, SCREENSHOT, fit=fit)), found


def test_the_border_that_is_found():
    fit = find_fit(made.jpeg(with_border(MENU, 60, 20, 10, 35)), SCREENSHOT)

    sides = (fit.left * 1920, fit.top * 1080, (1 - fit.right) * 1920, (1 - fit.bottom) * 1080)
    assert sides == pytest.approx((60, 20, 10, 35), abs=2)
    assert find_fit(made.jpeg(MENU), SCREENSHOT) == Fit()


def test_a_border_does_not_hide_a_difference():
    real = made.jpeg(with_border(made.menu(chosen=3), 40, 22, 40, 22))

    fit = find_fit(real, SCREENSHOT)
    assert compare(real, SCREENSHOT, AREAS, fit).different == ["list"]


def test_no_border_can_be_found_in_something_else():
    with pytest.raises(ValueError, match="does not show"):
        find_fit(made.jpeg(made.film()), SCREENSHOT)


def test_an_area_that_was_cut_off():
    fit = Fit(-0.05, -0.05, 1.05, 1.05)
    real = made.jpeg(cut_off(MENU, 87, 49))
    found = compare(real, SCREENSHOT, {"edge": (0, 0, 1280, 30), **AREAS}, fit)

    assert "edge: most of it is outside the real picture" in str(found)
    assert found.different == ["edge"]


def test_a_transparent_screenshot():
    picture = made.menu(size=SMALL).convert("RGBA")
    picture.paste((255, 255, 255, 0), (800, 420, 1200, 600))  # video would be here: black
    real = MENU.copy()
    real.paste("black", (1200, 630, 1800, 900))

    assert not (found := compare(made.jpeg(real), made.png(picture))), found


def test_areas_that_cannot_be_compared():
    with pytest.raises(ValueError, match="too small"):
        compare(SCREENSHOT, SCREENSHOT, {"dot": (100, 100, 10, 10)})
    with pytest.raises(ValueError, match="not inside"):
        compare(SCREENSHOT, SCREENSHOT, {"far": (1200, 0, 100, 100)})
