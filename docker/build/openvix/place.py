# SPDX-License-Identifier: GPL-2.0-or-later
"""Place the files of another commit, then what OpenViX needs to start on a pc.

Usage: place.py VERSION ROOT, like docker/pc/place.py.

This changes the installed files in the container, not the source:
- the source imports Components/RcModel.py but does not contain it;
- /proc/stb does not exist on a pc, and SystemInfo.py stops without it.
"""

import shutil
import sys
from pathlib import Path

import place_files

HERE = Path(__file__).resolve().parent
OLD = 'fileReadLine("/proc/stb/info/chipset")'
NEW = 'fileReadLine("/proc/stb/info/chipset", "")'


def main(version, root):
    place_files.main(version, root)
    components = Path(root, "usr/lib/enigma2/python/Components")
    if not (components / "RcModel.py").exists():
        shutil.copyfile(HERE / "RcModel.py", components / "RcModel.py")
    info = components / "SystemInfo.py"
    info.write_text(info.read_text(encoding="utf-8").replace(OLD, NEW), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
