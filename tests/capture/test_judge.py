# SPDX-License-Identifier: GPL-2.0-or-later
"""Black, noise, blocks and motion, in pictures made here. Every limit has both sides."""

import pytest

from dvb_testfarm.modules import capture
from dvb_testfarm.modules.capture import Shot, State, assess, judge

from . import pictures as made

FILM, MENU = made.film(), made.menu()


def shots(pictures, every=1.0):
    return [Shot(made.jpeg(one), number * every) for number, one in enumerate(pictures)]


@pytest.mark.parametrize("quality", [90, 60, 30, 15])
@pytest.mark.parametrize("picture", [FILM, MENU], ids=["film", "menu"])
def test_a_good_picture(picture, quality):
    look = judge(made.jpeg(picture, quality))

    assert look.state is State.PICTURE, look
    assert look.blocky < capture.BLOCKY / 2  # the blocks of the JPEG do not count


@pytest.mark.parametrize("size", [(1280, 720), (3840, 2160)])
def test_a_good_picture_of_another_size(size):
    for picture in (made.film(size=size), made.menu(size=size)):
        assert judge(made.jpeg(picture)).state is State.PICTURE


@pytest.mark.parametrize("sigma", [5, 10, 15])
def test_some_noise_is_still_a_picture(sigma):
    for picture in (FILM, MENU):
        look = judge(made.jpeg(made.noisy(picture, sigma)))
        assert look.state is State.PICTURE, look
        assert look.roughness < capture.ROUGH * 0.75


def test_an_enlarged_picture_has_no_blocks():
    for size in ((1280, 720), (720, 576)):
        enlarged = made.film(size=size).resize(made.FULL, made.Image.BICUBIC)
        assert judge(made.jpeg(enlarged)).state is State.PICTURE


@pytest.mark.parametrize("level", [0, 16])  # 16 is black in the range of video
@pytest.mark.parametrize("sigma", [1, 10])
def test_black(level, sigma):
    look = judge(made.jpeg(made.noisy(made.even(level), sigma)))

    assert look.state is State.BLACK, look
    assert look.brightest < capture.BLACK


def test_a_little_text_is_not_black():
    picture = made.even(0)
    made.ImageDraw.Draw(picture).text(
        (900, 500), "No signal", (120, 120, 120), made.ImageFont.load_default(30)
    )

    assert judge(made.jpeg(picture)).state is State.PICTURE


def test_a_dark_scene_is_not_black():
    look = judge(made.jpeg(made.brighter(FILM, 0.15)))

    assert look.state is State.PICTURE, look
    assert look.spread > capture.EVEN * 1.5


@pytest.mark.parametrize("color", [(0, 0, 200), (0, 180, 0), (128, 128, 128)])
def test_one_color(color):
    assert judge(made.jpeg(made.noisy(made.even(color), 5))).state is State.ONE_COLOR


@pytest.mark.parametrize("size", [made.FULL, (1280, 720)])
def test_noise(size):
    look = judge(made.jpeg(made.snow(size), 60))

    assert look.state is State.NOISE, look
    assert look.roughness > capture.ROUGH * 2


@pytest.mark.parametrize("quality", [90, 50])
@pytest.mark.parametrize("share", [0.03, 0.08, 0.2])
def test_blocks(share, quality):
    look = judge(made.jpeg(made.broken_blocks(FILM, share), quality))

    assert look.state is State.BLOCKS, look


@pytest.mark.parametrize("size", [(1280, 720), (720, 576)])
def test_blocks_in_video_that_was_enlarged(size):
    broken = made.broken_blocks(made.film(size=size), 0.05)

    look = judge(made.jpeg(broken.resize(made.FULL, made.Image.BICUBIC)))
    assert look.state is State.BLOCKS, look


def test_blocks_at_another_place_than_the_grid_are_a_picture():
    """A mosaic that is not where blocks meet was drawn on purpose."""
    broken = made.broken_blocks(FILM, 0.08)
    moved = made.ImageChops.offset(broken, 7, 5)

    assert judge(made.png(moved)).state is State.PICTURE


def test_one_area():
    picture = MENU.copy()
    picture.paste(made.even(0, (560, 320)), (1200, 640))
    data = made.jpeg(picture)

    assert judge(data).state is State.PICTURE
    assert judge(data, area=(1210, 650, 540, 300)).state is State.BLACK
    # Not at a multiple of 16, but the blocks are still where they are.
    broken = made.png(made.broken_blocks(FILM, 0.1))
    assert judge(broken, area=(333, 111, 1200, 800)).state is State.BLOCKS
    with pytest.raises(ValueError, match="not inside"):
        judge(data, area=(1900, 0, 100, 100))


# Motion


def test_still():
    seen = assess(shots([MENU] * 4))

    assert (seen.state, seen.changes, seen.still_for) == (State.STILL, 0, 3)


def test_still_with_noise_compression_and_changing_brightness():
    several = [
        made.brighter(made.noisy(MENU, 8, seed), factor)
        for seed, factor in enumerate((1, 0.94, 1.05, 0.9, 1))
    ]
    rows = [Shot(made.jpeg(one, 50 + 10 * n), n) for n, one in enumerate(several)]

    seen = assess(rows)
    assert seen.state is State.STILL, seen


def test_moving():
    seen = assess(shots([made.film(step) for step in range(4)]))

    assert (seen.state, seen.changes) == (State.MOVING, 3)


def test_only_a_clock_moves():
    rows = shots([made.menu(clock=f"12:3{number}") for number in range(4)])

    assert assess(rows).state is State.MOVING
    assert assess(rows, ignore=[(1640, 60, 200, 80)]).state is State.STILL
    assert assess(rows, area=(90, 170, 1020, 820)).state is State.STILL


def test_slow_motion_adds_up():
    """No picture differs from the one before, but the last differs from the first."""
    rows = []
    for number in range(12):
        picture = MENU.copy()
        level = 60 + number * 5
        picture.paste((level,) * 3, (1200, 650, 1500, 900))
        rows.append(Shot(made.png(picture), number))

    assert capture.changed_tiles(rows[0], rows[1]) == 0
    assert assess(rows).state is State.MOVING


def test_frozen_after_motion():
    film = [made.film(step) for step in range(4)]

    seen = assess(shots([*film, *[film[-1]] * 5]))
    assert (seen.state, seen.still_for) == (State.FROZEN, 5)
    seen = assess(shots([*film, *[film[-1]] * 4]))
    assert (seen.state, seen.still_for) == (State.MOVING, 4)


def test_a_menu_that_opens_is_not_frozen():
    assert assess(shots([FILM, *[MENU] * 8])).state is State.MOVING


@pytest.mark.parametrize(
    "bad, state",
    [
        (None, State.NO_SIGNAL),
        (made.even(0), State.BLACK),
        (made.snow(), State.NOISE),
        (made.broken_blocks(FILM, 0.1), State.BLOCKS),
    ],
)
def test_one_bad_picture_counts(bad, state):
    rows = shots([made.film(0), made.film(1), made.film(2)])
    rows.insert(1, Shot(bad and made.png(bad), 0.5))

    seen = assess(rows)
    assert seen.state is state
    assert f"({state} in 1)" in str(seen)


def test_no_signal_at_all():
    seen = assess([Shot(None, 0), Shot(None, 1)])

    assert (seen.state, seen.changes) == (State.NO_SIGNAL, 0)


def test_motion_needs_two_pictures():
    with pytest.raises(ValueError):
        assess(shots([MENU]))


def test_a_change_of_size_is_a_change():
    assert assess(shots([MENU, made.menu(size=(1280, 720))])).changes == 1


@pytest.mark.parametrize("data", [b"", b"<html>login</html>", made.jpeg(FILM)[:5000], b"GIF89a"])
def test_not_a_picture(data):
    with pytest.raises(ValueError, match="this is no picture"):
        judge(data)
