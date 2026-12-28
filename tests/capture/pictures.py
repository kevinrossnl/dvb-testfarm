# SPDX-License-Identifier: GPL-2.0-or-later
"""Pictures made here, the same every time: a film, a menu, and what can go wrong."""

import io
import random
from statistics import NormalDist

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont

FULL = (1920, 1080)
AVERAGE = 4  # of Pillow
MENU_AREAS = {
    "title": (100, 60, 900, 80),
    "list": (100, 180, 1000, 800),
    "help": (1200, 180, 600, 400),
}


def film(step=0, size=FULL, seed=1):
    """Hills, a sky and things that move, with the texture of a camera."""
    dice = random.Random(seed)
    picture = Image.new("RGB", (960, 540))
    draw = ImageDraw.Draw(picture)
    for y in range(540):
        draw.line((0, y, 960, y), (60 + y // 6, 90 + y // 5, 200 - y // 4))
    for _ in range(40):
        x, y, r = dice.randrange(960), dice.randrange(540), dice.randrange(10, 90)
        color = tuple(dice.randrange(20, 230) for _ in range(3))
        draw.ellipse((x - r + step * 6, y - r, x + r + step * 6, y + r), color)
    picture = picture.filter(ImageFilter.GaussianBlur(1.5)).resize(size, Image.BICUBIC)
    return noisy(picture, 3, seed + 1000 + step)


def menu(chosen=2, size=FULL, clock="12:34"):
    """A menu as enigma2 draws it: straight edges, text and one chosen line."""
    picture = Image.new("RGB", FULL, (18, 24, 40))
    draw = ImageDraw.Draw(picture)
    title, line = ImageFont.load_default(54), ImageFont.load_default(34)
    draw.rectangle((0, 0, 1920, 6), (200, 160, 40))
    draw.rectangle((0, 1073, 1920, 1080), (200, 160, 40))
    draw.rectangle((90, 170, 1110, 990), (30, 40, 66))
    draw.rectangle((1190, 170, 1810, 590), (52, 60, 82), (180, 180, 190))
    draw.text((110, 70), "Main menu", "white", title)
    draw.text((1650, 70), clock, "white", title)
    for number in range(14):
        y = 180 + number * 57
        if number == chosen:
            draw.rectangle((90, y, 1110, y + 56), (30, 110, 190))
        draw.text((120, y + 8), f"Line {number}: settings of the receiver", "white", line)
    for number in range(8):
        draw.text((1210, 185 + number * 45), "What this line does", (210, 210, 215), line)
    for number, color in enumerate(("red", "green", "yellow", "blue")):
        draw.rectangle((100 + number * 420, 1010, 400 + number * 420, 1022), color)
    return picture if size == FULL else picture.resize(size, Image.LANCZOS)


def noisy(picture, sigma, seed=1):
    """Add noise to every pixel, as a camera or a cheap converter does."""
    normal = NormalDist(128, sigma) if sigma else None
    table = [round(min(max(normal.inv_cdf((n + 0.5) / 256), 0), 255)) for n in range(256)]
    grain = Image.frombytes(
        "L", picture.size, random.Random(seed).randbytes(picture.width * picture.height)
    ).point(table)
    return ImageChops.add(picture, Image.merge("RGB", [grain] * 3), 1, -128)


def snow(size=FULL, seed=1):
    return Image.frombytes("L", size, random.Random(seed).randbytes(size[0] * size[1])).convert(
        "RGB"
    )


def broken_blocks(picture, share=0.08, size=16, seed=1):
    """Give some blocks the content of another place, as a decoder does that misses data."""
    dice, broken = random.Random(seed), picture.copy()
    across, down = picture.width // size, picture.height // size
    for _ in range(int(across * down * share / 6)):
        x, y = dice.randrange(across - 6), dice.randrange(down)
        for number in range(6):  # such damage comes in rows
            from_x, from_y = dice.randrange(across) * size, dice.randrange(down) * size
            part = picture.crop((from_x, from_y, from_x + size, from_y + size))
            if dice.random() < 0.5:  # only the average of the block is left
                part = part.resize((1, 1), AVERAGE).resize((size, size))
            broken.paste(part, ((x + number) * size, y * size))
    return broken


def brighter(picture, factor):
    return ImageEnhance.Brightness(picture).enhance(factor)


def even(level, size=FULL):
    return Image.new("RGB", size, (level,) * 3 if isinstance(level, int) else level)


def png(picture):
    data = io.BytesIO()
    picture.save(data, "png", compress_level=1)
    return data.getvalue()


def jpeg(picture, quality=80):
    data = io.BytesIO()
    picture.save(data, "jpeg", quality=quality)
    return data.getvalue()
