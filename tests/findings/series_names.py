# SPDX-License-Identifier: GPL-2.0-or-later
"""The edges around T7: recordings with names that are strange in other ways.

    python -m dvb_testfarm.findings.variants tests/findings/series_names.py \
        --dut-config DEVICES --dut-impact=reversible

T7 repaired names that are not UTF-8, for a service. Here a person opens the list of
recordings, with one strange name in it, and walks through it.
"""

import pytest

from dvb_testfarm.screens import Description
from dvb_testfarm.wait import wait_until

from . import home

COVERS = ["lib/python/Screens/MovieSelection.py", "lib/python/Components/MovieList.py"]
COVERS += ["lib/python/python_service.i", "lib/service/*", "lib/gui/elistboxcontent.cpp"]
pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")

NAMES = {
    "ordinary": b"an ordinary name",
    "latin-1": b"caf\xe9",
    "latin-1 and more": b"caf\xe9 \xff\xfe - \xe9t\xe9",
    "cut off UTF-8": "café".encode()[:-1],
    "only bytes": b"\xff",
    "newline": b"one\ntwo",
    "percent": b"100% %s %n %d",
    "color": b"\\c00ff0000red",
    "very long": b"y" * 250,
    "very long letters": ("ß" * 125).encode(),
    "right to left": "שלום ‮abc".encode(),
    "emoji": "🎬🇳🇱".encode(),
    "space": b" ",
    "quotes": b"a\"b'c&d<e>:f",
}
RECORDINGS = Description(
    "recordings here",
    shows="MovieSelection",
    opens="from Screens.MovieSelection import MovieSelection\nsession.open(MovieSelection)",
)


@pytest.mark.parametrize("name", NAMES)
def test_in_the_list(dut, screens, name):
    folder = b"media/hdd/movie/"
    video = home.MEDIA.read_bytes()
    files = {folder + b"first.ts": video, folder + NAMES[name] + b".ts": video}
    dut.write("/tmp/names.tar", home.archive(files))
    done = dut.run(["tar", "xf", "/tmp/names.tar", "-C", "/"])
    assert done.code == 0, done.stderr

    recordings = screens.open(RECORDINGS)
    # The list comes later than the screen.
    wait_until(lambda: recordings.read().rows >= len(files), 10, "the list of recordings")
    for key in ("down", "down", "up", "up"):
        recordings.press(key)
        recordings.picture()  # it draws before it answers

    assert recordings.is_open()
