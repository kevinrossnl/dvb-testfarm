# SPDX-License-Identifier: GPL-2.0-or-later
"""A series: every screen in every skin and every language, each with its own outcome.

It takes minutes and needs a device, so it only runs when somebody names it:

    pytest tests/screens/series.py --dut-config=replays/devices.yaml \
        --dut-impact=reversible
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.dut("enigma2.python", impact="reversible")

METRIX, PLAIN = SKINS = ("MetrixHD/skin.xml", "Plain/skin.xml")
SCREENS = {
    "main menu": {},
    "setup menu": {},
    "information menu": {},
    "shutdown menu": {},
    "setup": {"key": "Usage"},
    "message": {"text": "A question\nof two lines"},
    "text input": {"text": "abc"},
    "languages": {},
    "recordings": {},
    "sleep timer": {},
}
# The word for "Main Menu" shows that enigma2 really speaks this language.
LANGUAGES = {"en_US": "Main Menu", "de_DE": "Hauptmenü", "ar_EG": "القائمة الرئيسية"}


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize("skin", SKINS, ids=lambda skin: skin.split("/")[0])
@pytest.mark.parametrize("name", SCREENS)
def test_screen(screens, files, name, skin, language):
    if skin == PLAIN:
        content = Path(__file__).with_name("plain_skin.xml").read_bytes()
        files.put(f"/usr/share/enigma2/{PLAIN}", content)
    screens.use(skin=skin, language=language)
    word = screens.dut.python("result = _('Main Menu')")
    assert word == LANGUAGES[language]

    screen = screens.open(name, **SCREENS[name])

    view = screen.read()
    assert view.title
    assert view.cut_off == []
    screen.close()
