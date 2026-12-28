# SPDX-License-Identifier: GPL-2.0-or-later
"""The replays about pictures and keys measure what they say, on a device that pretends."""

import io
import re
from pathlib import Path

import pytest
from PIL import Image

from dvb_testfarm.both import Both
from dvb_testfarm.keyseq import KeySequence

from .conftest import load

REPLAYS = Path(__file__).resolve().parents[2] / "replays"
t21 = load(REPLAYS / "t21_key_closes_screen.py")
t22 = load(REPLAYS / "t22_alpha_test_gles.py")


class Display:
    """Draws the picture of t22 as enigma2 would, by one of the two rules."""

    def __init__(self, rule):
        self.rule = rule  # (scaled, palette) -> the lowest alpha that is drawn

    def write(self, path, data):
        self.file = data

    def python(self, source):
        self.width = int(re.search(r'size="(\d+),', source)[1])
        assert ('scale="1"' in source) == (self.width == 512)

    def picture(self):
        ramp = Image.open(io.BytesIO(self.file))
        lowest = self.rule(self.width != ramp.width, ramp.mode == "P")
        ramp = ramp.convert("RGBA").resize((self.width, t22.HEIGHT), Image.Resampling.NEAREST)
        display = Image.new("RGB", (1280, 720), t22.BLUE)
        mask = ramp.getchannel("A").point([255 * (alpha >= lowest) for alpha in range(256)])
        display.paste(ramp.convert("RGB"), (0, 0), mask)
        data = io.BytesIO()
        display.save(data, "png")
        return data.getvalue()


RULES = {
    "before": lambda scaled, palette: 128,
    "first commit": lambda scaled, palette: 1,
    "after": lambda scaled, palette: 128 if scaled or palette else 1,
}
WRONG = {"before": ["32 bits"], "first commit": t22.CONTROLS, "after": []}


@pytest.mark.parametrize("version", RULES)
def test_transparency(version):
    wrong = []
    for kind in t22.KINDS:
        try:
            t22.check(Display(RULES[version]), Both(), kind)
        except AssertionError:
            wrong.append(kind)

    assert wrong == WRONG[version]


def test_the_values_in_short():
    assert t22.short([3, 1, 2, 7, 7]) == "1-3, 7-7"


def test_forty_five_rounds():
    assert t21.ROUNDS == 45
    assert t21.ROUNDS % len(set(t21.SEQUENCES)) == 0
    assert all(str(KeySequence.parse(text)) == text for text in t21.SEQUENCES)
    assert t21.sequence(3, 60) == "exit +60 exit +60 exit +400 green"
