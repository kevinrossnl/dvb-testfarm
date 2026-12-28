# SPDX-License-Identifier: GPL-2.0-or-later
"""Change the skin MetrixHD of openATV until OpenViX can read it.

Usage: adapt_skin.py FOLDER
"""

import re
import sys
from pathlib import Path


def split_keys(text):
    """openATV knows keys="a,b"; OpenViX wants an element for every key."""
    return re.sub(
        r'<(menu|setup|screen) keys="([^"]*)"([^>]*?)/>',
        lambda m: "".join(f'<{m[1]} key="{key.strip()}"{m[3]}/>' for key in m[2].split(",")),
        text,
    )


def drop_colors(text):
    """OpenViX does not start when a skin has a name of a color that it does not know."""
    name = "(?:Scrollbar|Slider)(?:Foreground|Border)"
    return re.sub(rf'[ \t]*<color name="{name}" color="[^"]*" ?/>\n', "", text)


def main(folder):
    for name, change in (("skin_openatv.xml", split_keys), ("skin_base.xml", drop_colors)):
        path = Path(folder, name)
        old = path.read_text(encoding="utf-8")
        new = change(old)
        if new == old:
            sys.exit(f"{name}: nothing to change; is this another version of the skin?")
        path.write_text(new, encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
