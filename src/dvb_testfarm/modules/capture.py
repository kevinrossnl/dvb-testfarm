# SPDX-License-Identifier: GPL-2.0-or-later
"""Real pictures: look at what a receiver sends over HDMI. docs/capture.md explains it.

This module is off until a conftest.py or a test file turns it on:

    pytest_plugins = ["dvb_testfarm.modules.capture"]

Then a test can use the fixture `capture`. What takes the pictures is a Source, such
as a KVM. Which one, is up to the fixture `capture_source`; without one the test is
skipped. `HttpSource` fetches single pictures from an address; `PretendSource` has
pictures of its own.

Real pictures show what is on tv in somebody's home. They never go into the report,
only what was seen in them. The pictures themselves are in a private folder, for a
limited time.

It needs Pillow: pip install Pillow.
"""

import argparse
import contextlib
import io
import math
import os
import re
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

import pytest

from ..imagediff import compare as compare_pixels
from ..imagediff import corners, png
from ..outcome import NoResult, Reason
from ..report import evidence
from ..secrets import HIDDEN, Secret
from ..wait import wait_until

ACTION = "capture"  # for `forbidden` in devices.yaml

# The limits. docs/capture.md says why; tests/capture shows what falls on which side.
# Levels are of 255. A tile is one of 240x135 parts of a picture, 8x8 pixels of 1920x1080.
TILES = (240, 135)
BLACK = 30  # no tile of a black picture is brighter
EVEN = 12  # the tiles of a picture without anything in it differ by no more
ROUGH = 20  # noise is where even the calmest fifth of the tiles is this rough
CHANGED = 12  # a tile changed when it differs by more
MOVED = 2  # tiles; fewer is no motion
MOVING_BEFORE = 3  # changes after which a picture counts as moving
FROZEN_AFTER = 5  # seconds without a change, after it was moving
JUMP = 24  # an edge between two blocks, averaged over its length
BLOCKY = 0.01  # part of all places where blocks meet that has such an edge
ON_GRID = 4  # times as many edges where blocks meet as elsewhere
LINES = 4  # that have such edges, both across and down
TOLERANCE = 32  # a tile may differ this much from the screenshot
DIFFERENT = 3  # tiles that differ more make an area different
SMALLEST = 9  # tiles in an area

BLOCK = 16  # pixels in a macroblock, the unit in which video is decoded
VIDEO_SIZES = ((1920, 1080), (1280, 720), (720, 576))
LARGEST = (7680, 4320)
AVERAGE = 4  # how Pillow makes a picture smaller: the average of what becomes one pixel
MOST_BYTES = 64 * 1024 * 1024


class State(StrEnum):
    NO_SIGNAL = "no signal"  # the source says so, or shows its picture for that
    BLACK = "black"
    ONE_COLOR = "one color"
    NOISE = "noise"
    BLOCKS = "blocks"
    FROZEN = "frozen"  # it was moving, and stopped
    STILL = "still"
    MOVING = "moving"
    PICTURE = "picture"  # one picture with something in it: nothing is known about motion


# The first that was seen is what a watch says.
WORST_FIRST = (State.NO_SIGNAL, State.BLACK, State.ONE_COLOR, State.NOISE, State.BLOCKS)


# Pictures


def pillow():
    try:
        import PIL.Image
    except ImportError:
        raise RuntimeError("judging pictures needs Pillow: pip install Pillow") from None
    return PIL.Image


def read_picture(data):
    """Return a PNG or a JPEG as a picture with three colors, on black."""
    image = pillow()
    try:
        found = image.open(io.BytesIO(data), formats=("PNG", "JPEG"))
        if found.width > LARGEST[0] or found.height > LARGEST[1]:
            raise ValueError("it is too large")
        found.load()
    except (OSError, SyntaxError, ValueError, image.DecompressionBombError) as error:
        # Not the text of Pillow: it says little, and changes.
        why = "it is too large" if "large" in str(error) else "not a complete PNG or JPEG"
        raise ValueError(f"this is no picture: {why}") from None
    if found.mode in ("RGBA", "LA", "PA") or "transparency" in found.info:
        found = found.convert("RGBA")
        behind = image.new("RGBA", found.size, "black")
        behind.alpha_composite(found)
        found = behind
    return found.convert("RGB")


class Shot:
    """One picture from a source, or None when there was no signal."""

    def __init__(self, data, taken=None):
        self.data = data
        self.time = time.time() if taken is None else taken
        self._picture = self._tiles = None

    @property
    def picture(self):
        if self._picture is None and self.data is not None:
            self._picture = read_picture(self.data)
        return self._picture

    @property
    def tiles(self):
        """The brightness of every tile, as a small grey picture."""
        if self._tiles is None:
            self._tiles = tiles_of(self.picture.convert("L"))
        return self._tiles

    @property
    def size(self):
        return self.picture.size if self.data is not None else None

    def __repr__(self):  # never the picture itself: this ends up in messages
        what = "no signal" if self.data is None else f"{len(self.data)} bytes"
        return f"<Shot: {what}>"


def tiles_of(picture):
    return picture.resize(TILES, AVERAGE)


def percentile(histogram, part):
    """Return the level below which this part of the pixels is."""
    wanted, seen = part * sum(histogram), 0
    for level, count in enumerate(histogram):
        seen += count
        if seen >= wanted and count:
            return level
    return 255


# Judge one picture


class Readable:
    """pytest shows the repr of an object in a message, so that must be the short text."""

    def __repr__(self):
        return f"<{self}>"


@dataclass(frozen=True, repr=False)
class Look(Readable):
    """What one picture shows, and the numbers behind it."""

    state: State
    brightest: int = 0  # tile, in the color in which it is brightest
    spread: int = 0  # between two tiles, in the color in which it is largest
    roughness: int = 0  # of the calmest fifth
    blocky: float = 0  # part of the places where blocks meet that has an edge

    def __str__(self):
        if self.state is State.NO_SIGNAL:
            return str(self.state)
        return (
            f"{self.state} (brightest tile {self.brightest}, tiles differ {self.spread},"
            f" roughness {self.roughness}, edges of blocks {self.blocky:.1%})"
        )


def judge(data, area=None):
    """Say what a picture shows: the bytes of a PNG or JPEG, or a Shot.

    `area` is the only part to look at: x, y, width, height in pixels of the picture.
    """
    shot = data if isinstance(data, Shot) else Shot(data)
    if shot.data is None:
        return Look(State.NO_SIGNAL)
    from PIL import ImageChops, ImageFilter

    picture, start = shot.picture, (0, 0)
    whole = picture.size
    if area is not None:
        picture, start = picture.crop(corners(area, whole)), (area[0], area[1])
    # Every color by itself: to the eye, and as grey, blue is nearly black.
    levels = tiles_of(picture).getextrema()
    brightest, spread = max(top for _, top in levels), max(top - low for low, top in levels)
    if spread <= EVEN:
        state = State.BLACK if brightest <= BLACK else State.ONE_COLOR
        return Look(state, brightest, spread)
    grey = picture.convert("L")
    rough = ImageChops.difference(grey, grey.filter(ImageFilter.Kernel((3, 3), [1] * 9)))
    roughness = percentile(tiles_of(rough).histogram(), 0.2)
    if roughness >= ROUGH:
        return Look(State.NOISE, brightest, spread, roughness)
    blocky = max(blocks(grey, whole, start, size) for size in VIDEO_SIZES)
    state = State.BLOCKS if blocky >= BLOCKY else State.PICTURE
    return Look(state, brightest, spread, roughness, blocky)


def blocks(grey, whole, start, video):
    """Return how many of the places where blocks meet have an edge; 0 without a pattern.

    A picture that was decoded wrong has edges where the blocks of 16x16 pixels meet,
    in both directions. Other pictures have edges anywhere. `video` is the size of the
    video, that may have been enlarged to the `whole` picture. `start` is where `grey`
    begins in it.
    """
    across = block_edges(grey, whole[0] / video[0], whole[1] / video[1], start)
    turned = grey.transpose(pillow().Transpose.TRANSPOSE)
    down = block_edges(turned, whole[1] / video[1], whole[0] / video[0], start[::-1])
    return min(across, down)


def block_edges(grey, scale, along, start):
    """The same for the edges that go up and down."""
    from PIL import ImageChops

    image = pillow()
    step, length = BLOCK * scale, BLOCK * along
    reach = max(1, round(scale))  # enlarging spreads an edge over some pixels
    if step < 8 or length < 8 or grey.width < LINES * step or grey.height < LINES * length:
        return 0
    # Every pixel minus the one `reach` to the left. Averaged over the height of a block
    # the texture in a picture disappears, and an edge remains.
    left = ImageChops.offset(grey, reach, 0)
    first = math.ceil(start[1] / length) * length - start[1]
    rows = int((grey.height - first) / length)
    part = (0, first, grey.width, first + rows * length)
    strong = image.new("L", (grey.width, rows))
    for one, other in ((grey, left), (left, grey)):  # brighter, darker
        jump = ImageChops.subtract(one, other)
        jump = jump.resize((grey.width, rows), AVERAGE, part)
        strong = ImageChops.lighter(strong, jump)
    data, width = strong.tobytes(), grey.width
    counts = [sum(value > JUMP for value in data[x::width]) for x in range(width)]
    counts[:reach] = [0] * reach  # those came from the other side

    on, places, lines, number = 0, 0, 0, math.ceil(start[0] / step)
    grid = set()
    while (x := round(number * step) - start[0]) < width - 1:
        near = range(max(x - (reach > 1), 0), min(x + reach + (reach > 1), width))
        grid.update(near)
        if x >= reach:
            found = max(counts[place] for place in near)
            on, places, lines = on + found, places + rows, lines + (found > 0)
        number += 1
    elsewhere = [count for x, count in enumerate(counts) if x >= reach and x not in grid]
    if lines < LINES or not elsewhere:
        return 0
    share = on / places
    return share if share >= ON_GRID * sum(elsewhere) / (len(elsewhere) * rows) else 0


# Judge some pictures in a row


def alike(tiles, example, mask=None):
    """Return the tiles with the brightness and contrast of the example.

    A source that adjusts its brightness must not look like motion. A large change is
    not taken away: that is a fade. `mask` is where to look.
    """
    from PIL import ImageStat

    one, other = ImageStat.Stat(tiles, mask), ImageStat.Stat(example, mask)
    gain = other.stddev[0] / one.stddev[0] if one.stddev[0] > 1 else 1
    gain = min(max(gain, 0.8), 1.25)
    add = other.mean[0] - gain * one.mean[0]
    if abs(gain * one.mean[0] + add - one.mean[0]) > 30:
        return tiles
    return tiles.point([min(max(round(gain * level + add), 0), 255) for level in range(256)])


def changed_tiles(before, after, area=None, ignore=()):
    """Return how many tiles differ between two shots."""
    from PIL import ImageChops

    if before.size != after.size:
        return TILES[0] * TILES[1]
    different = ImageChops.difference(before.tiles, alike(after.tiles, before.tiles))
    looked_at = pillow().new("L", TILES, 0 if area else 255)
    if area:
        looked_at.paste(255, in_tiles(area, after.size))
    for part in ignore:
        looked_at.paste(0, in_tiles(part, after.size, around=True))
    return sum(ImageChops.multiply(different, looked_at).histogram()[CHANGED + 1 :])


def in_tiles(area, size, around=False):
    """Return the tiles inside an area, or all that it touches."""
    left, top, right, bottom = corners(area, size)
    across, down = TILES[0] / size[0], TILES[1] / size[1]
    first, last = (math.floor, math.ceil) if around else (math.ceil, math.floor)
    return first(left * across), first(top * down), last(right * across), last(bottom * down)


@dataclass(frozen=True, repr=False)
class Seen(Readable):
    """What some pictures in a row show."""

    state: State  # the worst that was seen
    looks: tuple  # a Look for every picture
    seconds: float  # between the first and the last
    changes: int  # how many pictures differ from the one before
    still_for: float  # seconds without a change, at the end
    shots: tuple = ()

    def __str__(self):
        counts = [
            f"{state} in {count}"
            for state in WORST_FIRST
            if (count := sum(look.state is state for look in self.looks))
        ]
        return (
            f"{self.state}: {len(self.looks)} pictures in {self.seconds:.1f} s,"
            f" {self.changes} changes, none in the last {self.still_for:.1f} s"
            + (f" ({', '.join(counts)})" if counts else "")
        )


def assess(shots, area=None, ignore=(), frozen_after=FROZEN_AFTER):
    """Say what these shots show together. They are in the order of time."""
    shots = tuple(shots)
    if len(shots) < 2:
        raise ValueError("it takes two pictures or more to see motion")
    looks = tuple(judge(shot, area) for shot in shots)
    changes, reference, last_change = 0, shots[0], shots[0].time
    for shot in shots[1:]:
        # With the last picture that was different, so that slow motion adds up.
        if None in (shot.data, reference.data):
            moved = shot.data is not reference.data
        else:
            moved = changed_tiles(reference, shot, area, ignore) >= MOVED
        if moved:
            changes, reference, last_change = changes + 1, shot, shot.time
    still_for = shots[-1].time - last_change
    states = {look.state for look in looks}
    state = next((state for state in WORST_FIRST if state in states), None)
    if state is None:
        if not changes:
            state = State.STILL
        elif changes >= MOVING_BEFORE and still_for >= frozen_after:
            state = State.FROZEN
        else:
            state = State.MOVING
    return Seen(state, looks, shots[-1].time - shots[0].time, changes, still_for, shots)


# Compare with the screenshot of enigma2


@dataclass(frozen=True)
class Fit:
    """Where the screenshot is in the real picture, in parts of its width and height.

    0, 0, 1, 1 is all of it. A tv or a source can show a picture smaller, with a border,
    or larger, so that the edges cannot be seen.
    """

    left: float = 0
    top: float = 0
    right: float = 1
    bottom: float = 1

    def __str__(self):
        sides = (self.left, self.top, 1 - self.right, 1 - self.bottom)
        if not any(sides):
            return "no border"
        names = ("left", "top", "right", "bottom")
        return "border " + ", ".join(
            f"{name} {side:.1%}" for name, side in zip(names, sides, strict=True)
        )


UNLIKE = 0.5  # what `find_fit` may leave of the difference with an even picture
MARGIN = 0.1  # the largest border, inside or outside, that `find_fit` looks for


def placed(picture, fit, size):
    """Return the part of the real picture that is the screenshot, and what can be seen."""
    image = pillow()
    width, height = picture.size
    smooth = image.Resampling.BILINEAR
    if min(fit.left, fit.top, 1 - fit.right, 1 - fit.bottom) >= 0:
        part = (fit.left * width, fit.top * height, fit.right * width, fit.bottom * height)
        return picture.resize(size, smooth, part), image.new("L", size, 255)
    across, down = math.ceil(width * MARGIN) + 1, math.ceil(height * MARGIN) + 1
    room = (width + 2 * across, height + 2 * down)
    padded, visible = image.new(picture.mode, room), image.new("L", room)
    padded.paste(picture, (across, down))
    visible.paste(255, (across, down, across + width, down + height))
    part = (
        across + fit.left * width,
        down + fit.top * height,
        across + fit.right * width,
        down + fit.bottom * height,
    )
    if part[0] < 0 or part[1] < 0 or part[2] > room[0] or part[3] > room[1]:
        raise ValueError("this fit is too far outside the picture")
    seen = visible.resize(size, smooth, part).point([0] * 255 + [255])
    return padded.resize(size, smooth, part), seen


def find_fit(real, screenshot):
    """Look for the screenshot in the real picture, and return the `Fit`.

    It needs a picture with something in it, up to the edges: a menu, not one line of
    text. Use it once for a source, with a picture that you know is right. It raises
    ValueError when the two do not show the same.
    """
    real, screenshot = read_picture(real).convert("L"), read_picture(screenshot).convert("L")
    from PIL import ImageChops, ImageStat

    image = pillow()

    def difference(fit, small, example):
        found, seen = placed(small, fit, example.size)
        found = alike(found, example, seen)
        return ImageStat.Stat(ImageChops.difference(found, example), seen).mean[0]

    fit, moves = Fit(), []
    for sides in (
        (1, 1, -1, -1),  # smaller
        (1, 0, -1, 0),  # narrower
        (0, 1, 0, -1),  # lower
        (1, 0, 1, 0),  # to the right
        (0, 1, 0, 1),  # down
    ):
        moves += [sides, tuple(-side for side in sides)]
    for side in range(4):
        moves += [tuple(sign * (place == side) for place in range(4)) for sign in (1, -1)]
    for width, steps in ((240, (0.02, 0.01, 0.005)), (960, (0.01, 0.004, 0.002, 0.001, 0.0005))):
        size = (width, round(width * screenshot.height / screenshot.width))
        small = real.resize(size, AVERAGE)
        example = screenshot.resize(size, AVERAGE)
        best = difference(fit, small, example)
        if width == 240:  # the size first, or it can stop at a wrong place
            for number in range(-9, 10):
                border = number / 100
                trial = Fit(border, border, 1 - border, 1 - border)
                if (found := difference(trial, small, example)) < best - 0.05:
                    fit, best = trial, found
        for step in steps:
            better = True
            while better:
                better = False
                for move in moves:
                    old = (fit.left, fit.top, fit.right, fit.bottom)
                    new = [round(a + step * b, 6) for a, b in zip(old, move, strict=True)]
                    outside = (-new[0], -new[1], new[2] - 1, new[3] - 1)
                    if max(map(abs, outside)) > MARGIN:
                        continue
                    trial = Fit(*new)
                    if (found := difference(trial, small, example)) < best - 0.005:
                        fit, best, better = trial, found, True
    # Compared with a picture of one color, in the middle of the levels.
    plain = ImageStat.Stat(example)
    middle = image.new("L", example.size, round(plain.mean[0]))
    nothing = ImageStat.Stat(ImageChops.difference(example, middle)).mean[0]
    if best > UNLIKE * nothing:
        raise ValueError("the real picture does not show what is in the screenshot")
    return fit


@dataclass(frozen=True)
class Colors:
    """How the levels of red, green and blue came over: times `gain`, plus `add`."""

    gain: tuple
    add: tuple

    def __str__(self):
        parts = (
            f"{name} x{gain:.2f}{add:+.0f}"
            for name, gain, add in zip(("red", "green", "blue"), self.gain, self.add, strict=True)
        )
        near = [
            text
            for text, gain, add in (
                ("as sent", 1, 0),
                ("the range 16-235 shown as 0-255", 219 / 255, 16),
                ("the range 0-255 taken for 16-235", 255 / 219, -18.6),
            )
            if all(abs(one - gain) < 0.05 for one in self.gain)
            and all(abs(one - add) < 6 for one in self.add)
        ]
        return ", ".join([*parts, *near])


# A larger difference in color is not corrected, so it shows as a difference.
GAINS, ADDED = (0.8, 1.25), (-30, 30)


def measure_colors(real, screenshot, visible):
    """Compare the levels of the tiles, and return the `Colors`. Tiles that differ in
    content do not count: the ones that fit worst are left out."""
    gains, added = [], []
    used = [place for place, seen in enumerate(visible.tobytes()) if seen]
    for one, other in zip(real.split(), screenshot.split(), strict=True):
        there, here = other.tobytes(), one.tobytes()
        places, gain, add = used, 1.0, 0.0
        for _ in range(4):
            if len(places) < 100:
                gain, add = 1.0, 0.0
                break
            count = len(places)
            x = sum(there[place] for place in places) / count
            y = sum(here[place] for place in places) / count
            spread = sum((there[place] - x) ** 2 for place in places) / count
            both = sum((there[place] - x) * (here[place] - y) for place in places) / count
            gain = min(max(both / spread, GAINS[0]), GAINS[1]) if spread > 25 else 1.0
            add = min(max(y - gain * x, ADDED[0]), ADDED[1])
            left = {place: abs(here[place] - gain * there[place] - add) for place in used}
            limit = max(8, 2 * sorted(left.values())[len(left) // 2])
            places = [place for place in used if left[place] <= limit]
        gains.append(gain)
        added.append(add)
    return Colors(tuple(gains), tuple(added))


@dataclass(frozen=True, repr=False)
class Area(Readable):
    """How one area of the real picture differs from the screenshot."""

    name: str
    count: int  # tiles that differ
    total: int  # tiles that can be seen
    unseen: int  # tiles that fall outside the real picture
    largest: int  # difference, of 255

    def __bool__(self):
        return self.count >= DIFFERENT or self.unseen > self.total

    def __str__(self):
        if self.unseen > self.total:
            return f"{self.name}: most of it is outside the real picture"
        text = f"{self.name}: {'different' if self else 'the same'}, {self.count} of"
        text += f" {self.total} tiles differ"
        if self.count:
            text += f", by at most {self.largest} of 255"
        return text + (f", {self.unseen} are outside the real picture" if self.unseen else "")


@dataclass(frozen=True, repr=False)
class Comparison(Readable):
    """True when something differs, as with `imagediff`."""

    areas: dict  # name: Area
    fit: Fit
    colors: Colors
    picture: bytes  # a PNG: the tiles, with every difference marked

    @property
    def different(self):
        return [name for name, area in self.areas.items() if area]

    def __bool__(self):
        return bool(self.different)

    def __str__(self):
        areas = sorted(self.areas.values(), key=lambda area: not area)  # what differs first
        return "; ".join([*map(str, areas), str(self.fit), str(self.colors)])


def compare(real, screenshot, areas=None, fit=None, tolerance=TOLERANCE):
    """Compare a real picture with a screenshot, both the bytes of a PNG or JPEG.

    `areas` has a name and x, y, width, height in pixels of the *screenshot* for every
    area. `fit` is where the screenshot is in the real picture; None for all of it.
    """
    fit = fit or Fit()
    real, screenshot = read_picture(real), read_picture(screenshot)
    areas = {"all": (0, 0, *screenshot.size)} if areas is None else areas
    parts = {}
    for name, area in areas.items():
        left, top, right, bottom = parts[name] = in_tiles(area, screenshot.size)
        if right <= left or bottom <= top or (right - left) * (bottom - top) < SMALLEST:
            raise ValueError(f"the area {name!r} is too small to compare")
    # First as large as the screenshot, so that both are averaged in the same way.
    found, visible = placed(real, fit, screenshot.size)
    found, wanted = tiles_of(found), tiles_of(screenshot)
    visible = tiles_of(visible).point([0] * 255 + [255])  # tiles that are there completely
    colors = measure_colors(found, wanted, visible)
    table = []
    for gain, add in zip(colors.gain, colors.add, strict=True):
        table += [min(max(round((level - add) / gain), 0), 255) for level in range(256)]
    found = found.point(table)
    found.paste(wanted, mask=visible.point(lambda level: 255 - level))  # no difference there

    before, after, results = png(wanted), png(found), {}
    for name, (left, top, right, bottom) in parts.items():
        place = (left, top, right - left, bottom - top)
        one = compare_pixels(before, after, area=place, tolerance=tolerance)
        total = visible.crop((left, top, right, bottom)).histogram()[255]
        results[name] = Area(name, one.count, total, one.total - total, one.largest)
    picture = compare_pixels(before, after, tolerance=tolerance).picture
    return Comparison(results, fit, colors, picture)


# Where pictures come from


class Source(ABC):
    """The connection point for whatever takes pictures of the HDMI signal.

    Raise NoResult(Reason.CONNECTION, ...) when it cannot be reached. `take` is for the
    test; write `fetch`.
    """

    # Some sources show a picture of their own when there is no signal, such as a text on
    # blue. Put the bytes of those pictures here.
    no_signal_pictures = ()

    def open(self):  # noqa: B027 - not every source has something to do here
        """Get ready."""

    @abstractmethod
    def fetch(self):
        """Return the picture of this moment as the bytes of a PNG or JPEG.

        None means that there is no signal. Do not return None for anything else.
        """

    def close(self):  # noqa: B027
        """Stop. Also called when `open` failed."""

    def take(self):
        """Return a `Shot`."""
        data = self.fetch()
        shot = Shot(data)
        if data is None:
            return shot
        try:
            shot.picture  # noqa: B018 - so that a broken picture is a fault of the source
        except ValueError as error:
            raise NoResult(Reason.CONNECTION, f"the source of the picture: {error}") from None
        for example in self.no_signal_pictures:
            known = Shot(example)
            same = known.size == shot.size
            if same and changed_tiles(known, shot) < MOVED:
                return Shot(None, shot.time)
        return shot


class PretendSource(Source):
    """Pictures of your own, one after the other. The last one stays.

    pictures   bytes of a PNG or JPEG, or None for no signal; or something to call that
               returns one, such as `dut.picture`
    """

    def __init__(self, pictures):
        self._next = pictures if callable(pictures) else None
        self._pictures = [] if callable(pictures) else list(pictures)
        if not callable(pictures) and not self._pictures:
            raise ValueError("a pretended source needs at least one picture")

    def fetch(self):
        if self._next:
            return self._next()
        return self._pictures.pop(0) if len(self._pictures) > 1 else self._pictures[0]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """The password must not travel to another address."""

    def redirect_request(self, *arguments):
        return None


class HttpSource(Source):
    """An address that answers with one PNG or JPEG, as many KVMs have.

    url               without a login or a password in it
    user, password    for a login with basic authentication; the password is a Secret
    headers           names with a value; a Secret when it may not be seen
    ca_file           the certificate of the source, when it made that itself
    no_signal_codes   the HTTP codes with which it says that there is no signal. Only fill
                      this in when you have seen it do that: a source that is broken must
                      not look like a receiver without a signal
    """

    def __init__(
        self,
        url,
        user=None,
        password=None,
        headers=None,
        ca_file=None,
        timeout=10,
        no_signal_codes=(),
        no_signal_pictures=(),
    ):
        if not re.fullmatch(r"https?://[^/?#@\s]+(/[^#\s]*)?", url):
            raise ValueError(
                "the address must be like https://example.com/picture, without a login"
            )
        if (user is None) != (password is None):
            raise ValueError("give both a user and a password, or neither")
        for secret in (password, *(headers or {}).values()):
            if secret is not None and not isinstance(secret, (Secret, str)):
                raise TypeError("a header must be text or a Secret")
        if isinstance(password, str):
            raise TypeError("the password must be a Secret, so that it stays hidden")
        self._url, self._user, self._password = url, user, password
        self._headers, self._timeout = dict(headers or {}), timeout
        self._codes, self.no_signal_pictures = tuple(no_signal_codes), tuple(no_signal_pictures)
        context = ssl.create_default_context(cafile=ca_file)
        # A source is close by. Without this its password would go to a proxy.
        self._opener = urllib.request.build_opener(
            NoRedirect,
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=context),
        )

    def __repr__(self):
        return "<HttpSource>"

    def _request(self):
        request = urllib.request.Request(self._url, headers={"Cache-Control": "no-cache"})
        for name, value in self._headers.items():
            if isinstance(value, Secret):
                value = value.reveal()
                HIDDEN.add(value)
            request.add_header(name, value)
        if self._password is not None:
            from base64 import b64encode

            password = self._password.reveal()
            login = b64encode(f"{self._user}:{password}".encode()).decode()
            HIDDEN.add(password)
            HIDDEN.add(login)
            request.add_header("Authorization", f"Basic {login}")
        return request

    def fetch(self):
        try:
            with self._opener.open(self._request(), timeout=self._timeout) as answer:
                if answer.status in self._codes:
                    return None
                if answer.headers.get_content_maintype() == "multipart":
                    raise NoResult(
                        Reason.ERROR,
                        "the source of the picture sends a stream, not one picture;"
                        " look for another address",
                        repeat=False,
                    )
                data = answer.read(MOST_BYTES + 1)
        except urllib.error.HTTPError as error:
            error.close()
            if error.code in self._codes:
                return None
            why = {
                401: "it refuses the login",
                403: "it refuses the login",
                404: "there is nothing at that address",
            }
            text = why.get(error.code, f"it answers {error.code}")
        except (OSError, ValueError, urllib.error.URLError) as error:
            cause = getattr(error, "reason", error)  # its text can hold the address
            text = f"no answer ({type(cause).__name__})"
        except Exception as error:  # http.client: an answer that is cut off
            if isinstance(error, NoResult) or not type(error).__module__.startswith("http."):
                raise
            text = f"no answer ({type(error).__name__})"
        else:
            if len(data) <= MOST_BYTES:
                return data
            text = "its picture is too large"
        raise NoResult(Reason.CONNECTION, f"the source of the picture: {text}")


# Where pictures stay


NAME = re.compile(r"(\d{8}T\d{6})Z-[0-9a-f]{8}\.(png|jpg)")
KEEP = 24  # hours


def default_folder():
    state = os.environ.get("XDG_STATE_HOME") or "~/.local/state"
    return Path(state).expanduser() / "dvb-testfarm" / "captures"


class Store:
    """A private folder for real pictures. They are deleted after `keep_hours`.

    With 0 nothing is ever written. Pictures can only be deleted while something runs:
    at the start and the end of each run, and with `clean` on the command line.
    """

    def __init__(self, folder=None, keep_hours=KEEP):
        if not math.isfinite(keep_hours) or keep_hours < 0:
            raise ValueError("keep_hours must be 0 or more")
        self.folder = Path(folder or default_folder()).expanduser().resolve()
        if any((path / ".git").exists() for path in (self.folder, *self.folder.parents)):
            raise ValueError("the folder for real pictures is in a git repository")
        self.keep_hours = keep_hours

    def save(self, shot):
        """Save a picture and return the name of the file; None when nothing is kept."""
        if not self.keep_hours or shot.data is None:
            return None
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.folder.chmod(0o700)
        kind, data = evidence.pixels(shot.data)  # without texts that a file can hold
        moment = datetime.fromtimestamp(shot.time, UTC).strftime("%Y%m%dT%H%M%S")
        end = "png" if kind == "image/png" else "jpg"
        name = f"{moment}Z-{secrets.token_hex(4)}.{end}"
        file = os.open(self.folder / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with open(file, "wb") as opened:
            opened.write(data)
        return name

    def clean(self, now=None):
        """Delete what is too old, and return how many. Other files are left alone."""
        now, count = time.time() if now is None else now, 0
        for path in self.folder.iterdir() if self.folder.is_dir() else ():
            found = NAME.fullmatch(path.name)
            if not found:
                continue
            taken = datetime.strptime(found[1], "%Y%m%dT%H%M%S").replace(tzinfo=UTC).timestamp()
            # A moment that is still to come: the clock was wrong. Do not keep that forever.
            if abs(now - taken) >= self.keep_hours * 3600:
                path.unlink(missing_ok=True)  # another run can be cleaning too
                count += 1
        return count


# For the test


class Capture:
    """What a test gets: the real picture of this device."""

    def __init__(self, source, store, allowed=lambda: None, clock=time.time, sleep=time.sleep):
        self._source, self._store, self._allowed = source, store, allowed
        self._clock, self._sleep = clock, sleep
        self.fit = None  # used by `compare`; see `find_fit`
        self.notes = []  # for the report

    def take(self):
        """Return the picture of this moment, as a `Shot`."""
        self._allowed()
        shot = self._source.take()
        shot.time = self._clock()
        return shot

    def look(self, area=None):
        """Take one picture and return what it shows, as a `Look`."""
        shot = self.take()
        look = judge(shot, area)
        self._note(shot, look)
        return look

    def watch(self, seconds=6, every=0.5, area=None, ignore=(), frozen_after=FROZEN_AFTER):
        """Take pictures for some seconds, and return what they show, as `Seen`."""
        shots = [self.take()]
        while shots[-1].time - shots[0].time < seconds or len(shots) < 3:
            self._sleep(every)
            shots.append(self.take())
        seen = assess(shots, area, ignore, frozen_after)
        # Of every state the first picture, or the last when all is well.
        first = {look.state: number for number, look in reversed(list(enumerate(seen.looks)))}
        first.pop(State.PICTURE, None)
        for number in sorted(first.values()) or [len(shots) - 1]:
            self._note(shots[number], seen.looks[number])
        self._note(None, seen)
        return seen

    def wait_for(self, *states, timeout=20, every=0.5, area=None):
        """Wait until one picture shows one of these states; return the `Look`.

        Without a state it waits for `picture`.
        """
        wanted = {State(state) for state in states} or {State.PICTURE}
        if wrong := wanted & {State.STILL, State.MOVING, State.FROZEN}:
            raise ValueError(f"one picture cannot show {', '.join(wrong)}; use `watch`")
        last = []

        def seen():
            shot = self.take()
            last[:] = [shot, judge(shot, area)]
            return last[1] if last[1].state in wanted else None

        what = " or ".join(sorted(wanted))
        try:
            return wait_until(seen, timeout, f"{what} on HDMI", interval=every)
        except TimeoutError:
            raise AssertionError(
                f"waited {timeout:g} s for {what} on HDMI; the last picture: {last[1]}"
            ) from None
        finally:
            if last:
                self._note(*last)

    def wait_for_motion(self, timeout=20, every=0.5, area=None, ignore=()):
        """Wait until something moves: until two pictures differ, both with something in it."""
        self._allowed()
        end, before = self._clock() + timeout, None
        while True:
            shot = self.take()
            look = judge(shot, area)
            good = look.state is State.PICTURE
            if good and before and changed_tiles(before, shot, area, ignore) >= MOVED:
                self._note(shot, look)
                return
            before = (before or shot) if good else None
            if self._clock() >= end:
                self._note(shot, look)
                raise AssertionError(f"nothing moved in {timeout:g} s; the last picture: {look}")
            self._sleep(every)

    def compare(self, screenshot, areas=None, fit=None, tolerance=TOLERANCE):
        """Compare the picture of this moment with a screenshot; see `compare`."""
        shot = self.take()
        if shot.data is None:
            raise AssertionError("there is no signal to compare the screenshot with")
        found = compare(shot.data, screenshot, areas, fit or self.fit, tolerance)
        self._note(shot, found)
        return found

    def _note(self, shot, text):
        name = shot and self._store.save(shot)
        moment = datetime.fromtimestamp(shot.time if shot else self._clock(), UTC)
        self.notes.append(f"{moment:%H:%M:%S} UTC  {text}" + (f"  {name}" if name else ""))


# For the whole run, so that pytest asks for it before it takes a device.
@pytest.fixture(scope="session")
def capture_source():
    """Return the Source to use. Make a fixture with this name in your conftest.py."""
    pytest.skip("no source of real pictures is connected; see `capture_source` in docs/capture.md")


@pytest.fixture(scope="session")
def capture_store():
    """Return the Store to use. Make a fixture with this name for another time or folder."""
    return Store()


@pytest.fixture
def capture(dut, capture_source, capture_store):
    """The real picture of the device under test. What was seen ends up in the report."""
    seen = Capture(capture_source, capture_store, allowed=lambda: dut.check_allowed(ACTION))
    try:
        capture_store.clean()
        capture_source.open()
        yield seen
    finally:
        try:
            capture_source.close()
        finally:
            capture_store.clean()
            if seen.notes:
                evidence.log("capture", "\n".join(seen.notes))


# On the command line, to try a source. docs/capture.md has the steps.


def try_source(source, store, count, every, say=print, clock=time.monotonic, sleep=time.sleep):
    """Take pictures, say how fast and how large, and what they show."""
    shots, took, start = [], [], clock()
    for number in range(count):
        if number:
            sleep(every)
        before = clock()
        shots.append(source.take())
        took.append(clock() - before)
    seconds = clock() - start
    sizes = {f"{shot.size[0]}x{shot.size[1]}" for shot in shots if shot.data}
    kinds = {evidence.pixels(shot.data)[0] for shot in shots if shot.data}
    different = len({shot.data for shot in shots})
    say(f"pictures: {count} in {seconds:.1f} s, {different} different")
    say(f"time for one: {min(took) * 1000:.0f} to {max(took) * 1000:.0f} ms")
    say(f"size: {', '.join(sorted(sizes)) or 'none'}")
    say(f"type: {', '.join(sorted(kinds)) or 'none'}")
    say(f"first: {judge(shots[0])}")
    if count > 1:
        say(f"together: {assess(shots)}")
    if name := store.save(shots[-1]):
        say(f"the last one is kept for {store.keep_hours:g} hours: {store.folder / name}")


def main(arguments=None):
    parser = argparse.ArgumentParser(prog="python -m dvb_testfarm.modules.capture")
    parser.add_argument("--folder", help="for real pictures (default: a private one)")
    parser.add_argument("--keep-hours", type=float, default=KEEP, metavar="N")
    commands = parser.add_subparsers(dest="command", required=True)
    trial = commands.add_parser("try", help="take pictures and say what they show")
    trial.add_argument("--count", type=int, default=5, metavar="N")
    trial.add_argument("--every", type=float, default=0.5, metavar="SECONDS")
    against = commands.add_parser("compare", help="compare with a screenshot of enigma2")
    commands.add_parser("clean", help="delete pictures that are too old")
    for command in (trial, against):
        command.add_argument("url", help="an address that gives one PNG or JPEG")
        command.add_argument("--user", help="the password comes from CAPTURE_PASSWORD")
        command.add_argument("--ca-file", help="the certificate of the source")
        command.add_argument(
            "--no-signal-code",
            type=int,
            action="append",
            default=[],
            metavar="CODE",
            help="the HTTP code with which it says that there is no signal",
        )
    against.add_argument("screenshot", help="a PNG or JPEG")
    given = parser.parse_args(arguments)
    if given.command == "try" and (given.count < 1 or given.every < 0):
        parser.error("--count must be 1 or more, and --every 0 or more")
    try:
        store = Store(given.folder, given.keep_hours)
        print(f"deleted because of their age: {store.clean()}")
        if given.command == "clean":
            return 0
        password = None
        if given.user is not None:
            value = os.environ.get("CAPTURE_PASSWORD")
            if not value:
                parser.error("--user needs a password in the variable CAPTURE_PASSWORD")
            password = Secret("CAPTURE_PASSWORD", value)
        source = HttpSource(
            given.url,
            given.user,
            password,
            ca_file=given.ca_file,
            no_signal_codes=given.no_signal_code,
        )
        with contextlib.closing(source):
            source.open()
            if given.command == "try":
                try_source(source, store, given.count, given.every)
                return 0
            screenshot = Path(given.screenshot).read_bytes()
            shot = source.take()
            if shot.data is None:
                print("there is no signal", file=sys.stderr)
                return 1
            fit = find_fit(shot.data, screenshot)
            found = compare(shot.data, screenshot, fit=fit)
            print(str(found).replace("; ", "\n"))
            print(f"use: {fit!r}")
            if name := store.save(shot):
                print(f"kept for {store.keep_hours:g} hours: {store.folder / name}")
            return 1 if found else 0
    except NoResult as error:
        print(error.detail, file=sys.stderr)
    except (OSError, ValueError) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
