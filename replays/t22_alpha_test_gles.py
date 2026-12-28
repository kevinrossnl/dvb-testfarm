# SPDX-License-Identifier: GPL-2.0-or-later
"""Half transparent pixels of a picture, drawn with OpenGL ES.

    python -m dvb_testfarm.replay \
        2b14e2b863b707a04fac63de984acb156fd11fde..9f5a0de4bed3c8fe7aaf080ebfef345c036acce8 \
        replays/t22_alpha_test_gles.py --dut-config replays/devices.yaml \
        --dut-impact=reversible --dut-report=out

openATV enigma2, pull request 4125, two commits. A skin can say alphatest="on":
draw a pixel, or leave what is below it. Without OpenGL enigma2 has two rules. A
picture with 32 bits in its own size leaves only what is fully transparent. One
that is scaled, or that has a palette, leaves all below 128. With OpenGL ES the
second rule counted for every picture, so half transparent pixels were lost.

The first commit used the first rule for every picture. That repaired one kind and
broke the others, which a reviewer noticed. To see that, replay only that commit:
4e28aacdcc3c627d607fe587441dc4901105029e. The controls then fail after it.
"""

import io

import pytest

from dvb_testfarm.replay import control
from dvb_testfarm.wait import wait_until

pytestmark = pytest.mark.dut("enigma2.python", "enigma2.drawing=egl", impact="reversible")

ALPHAS = range(256)
HEIGHT = 20
WHITE, BLUE = (255, 255, 255), (0, 0, 255)

# How wide the picture is on the screen, and whether it has a palette. Each has the
# 256 values of alpha next to each other. A pixel that is not drawn stays blue.
KINDS = {
    "32 bits": (256, False),
    "32 bits, scaled": (512, False),
    "palette": (256, True),
    "palette, scaled": (512, True),
}
RULES = {kind: range(128, 256) for kind in KINDS} | {"32 bits": range(1, 256)}
CONTROLS = [kind for kind in KINDS if kind != "32 bits"]

SHOW = """
from Screens.Screen import Screen

class Ramp(Screen):
    skin = '''
    <screen name="Ramp" position="0,0" size="WIDTH,HEIGHT" flags="wfNoBorder">
        <eLabel position="0,0" size="WIDTH,HEIGHT" zPosition="0" backgroundColor="#000000ff" />
        <ePixmap position="0,0" size="WIDTH,HEIGHT" zPosition="1" pixmap="/tmp/ramp.png"
            alphatest="on" scale="SCALE" />
    </screen>'''

session.open(Ramp)
"""


def ramp(palette):
    """Return a white PNG of which column x has alpha x."""
    from PIL import Image

    data = io.BytesIO()
    if palette:
        picture = Image.new("P", (len(ALPHAS), HEIGHT))
        picture.putpalette(WHITE * len(ALPHAS))
        picture.putdata([*ALPHAS] * HEIGHT)
        picture.save(data, "png", transparency=bytes(ALPHAS))
    else:
        picture = Image.new("RGBA", (len(ALPHAS), HEIGHT))
        picture.putdata([(*WHITE, alpha) for alpha in ALPHAS] * HEIGHT)
        picture.save(data, "png")
    return data.getvalue()


def show(dut, kind):
    """Show the picture of this kind, and return a part of the display with only that."""
    from dvb_testfarm.imagediff import crop

    width, palette = KINDS[kind]
    dut.write("/tmp/ramp.png", ramp(palette))
    source = SHOW.replace("WIDTH", str(width)).replace("HEIGHT", str(HEIGHT))
    dut.python(source.replace("SCALE", "1" if width > len(ALPHAS) else "0"))
    last = []

    def still():  # a new screen may fade in
        last.append(crop(dut.picture(), (0, 0, width, HEIGHT)))
        return len(last) > 1 and last[-1] == last[-2] and BLUE in colors(last[-1])

    wait_until(still, 20, "the screen with the picture")
    return last[-1]


def colors(data):
    from PIL import Image

    picture = Image.open(io.BytesIO(data)).convert("RGB")
    return [picture.getpixel((x, HEIGHT // 2)) for x in range(picture.width)]


def drawn(data):
    """Return the values of alpha of which a pixel was drawn, in short: 128-255."""
    row = colors(data)
    step = len(row) // len(ALPHAS)
    return short(x // step for x, color in enumerate(row) if color != BLUE)


def short(values):
    values, parts = sorted(set(values)), []
    for value in values:
        if parts and value == parts[-1][1] + 1:
            parts[-1][1] = value
        else:
            parts.append([value, value])
    return ", ".join(f"{first}-{last}" for first, last in parts)


@pytest.fixture
def gles(dut):
    """enigma2 must really draw with OpenGL ES. If that does not start it draws without."""
    info = dut.python("from enigma import getGraphicsInfo; result = getGraphicsInfo()")
    if info.get("backend") != "e2egl":
        pytest.skip(f"enigma2 does not draw with OpenGL ES here: {info}")


def check(dut, both, kind):
    data = show(dut, kind)
    both.picture(f"{kind}: alpha 0 to 255", data)
    assert drawn(data) == short(RULES[kind])


def test_32_bits(dut, gles, both):
    check(dut, both, "32 bits")


@control
@pytest.mark.parametrize("kind", CONTROLS)
def test_scaled_or_palette(dut, gles, both, kind):
    check(dut, both, kind)


@control
@pytest.mark.parametrize("kind", KINDS)
def test_the_rule_without_opengl(dut, screens, both, kind):
    """What is right is what the same enigma2 draws without OpenGL."""
    screens.use(settings={"config.usage.osdRenderer": "framebuffer"})
    info = dut.python("from enigma import getGraphicsInfo; result = getGraphicsInfo()")
    assert info.get("backend") != "e2egl"

    check(dut, both, kind)
