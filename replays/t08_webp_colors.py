# SPDX-License-Identifier: GPL-2.0-or-later
"""The colors of a WebP picture.

    python -m dvb_testfarm.replay d1762b8264 replays/t08_webp_colors.py \
        --dut-config replays/devices.yaml

openATV enigma2, commit d1762b8264. enigma2 keeps a pixel as blue, green, red.
The loader for WebP asked for red, green, blue, so red and blue changed places.
The other formats were right.
"""

import json

import pytest

from dvb_testfarm.replay import control

COVERS = ["lib/gdi/epng.*", "lib/gdi/picload.*", "lib/python/Tools/LoadPixmap.py"]
pytestmark = pytest.mark.dut("enigma2.python", impact="safe")

# Not only red and blue: green and grey look right in both versions. The last
# one is half transparent.
COLORS = [(255, 0, 0, 255), (0, 0, 255, 255), (0, 255, 0, 255), (200, 100, 50, 128)]

MAKE = """
import json, sys
from PIL import Image

path, colors = sys.argv[1], json.loads(sys.argv[2])
picture = Image.new("RGBA", (len(colors), 1))
picture.putdata([tuple(color) for color in colors])
picture.save(path, **({"lossless": True, "exact": True} if path.endswith("webp") else {}))
"""

# savePNG writes the pixels as enigma2 has them in memory.
LOAD = """
from enigma import savePNG
from Tools.LoadPixmap import LoadPixmap

pixmap = LoadPixmap(PATH)  # keep it: __deref__ does not
result = savePNG("/tmp/out.png", pixmap.__deref__())
"""

READ = """
import json
from PIL import Image

print(json.dumps(list(Image.open("/tmp/out.png").convert("RGBA").getdata())))
"""


def in_container(dut, source, *arguments):
    # The Python that has Pillow. In openATV that is another one than `python3`.
    python = "python3.13" if dut.properties()["enigma2.variant"] == "openatv" else "python3"
    done = dut.run([python, "-c", source, *arguments])
    assert done.code == 0, done.stderr
    return done.stdout


def colors_after(dut, path):
    in_container(dut, MAKE, path, json.dumps(COLORS))
    dut.python(LOAD.replace("PATH", json.dumps(path)))
    return [tuple(color) for color in json.loads(in_container(dut, READ))]


def test_webp(dut):
    if dut.properties()["enigma2.variant"] == "openpli":
        pytest.skip("OpenPLi does not load WebP")
    assert colors_after(dut, "/tmp/in.webp") == COLORS


@control
def test_png(dut):
    """The same pixels as PNG: the way of measuring does not change colors itself."""
    assert colors_after(dut, "/tmp/in.png") == COLORS
