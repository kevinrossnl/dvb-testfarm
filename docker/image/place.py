# SPDX-License-Identifier: GPL-2.0-or-later
"""Put the files of a commit in an image, before enigma2 starts.

Usage: place.py VERSION ROOT

VERSION is the output of commit.py. Without it the image stays as it is. An image
holds compiled Python only (skin.pyc). Python takes a source file next to it
first, so that is where the new version goes. Files of a plugin that is not in
the image are skipped, and listed.
"""

import json
import shutil
import sys
from pathlib import Path


def main(version, root):
    version, python = Path(version), Path(root, "usr/lib/enigma2/python")
    if not version.exists():
        return
    found, skipped = json.loads((version / "version.json").read_text()), []
    for path, letter in found["python"].items() if not found["needs_build"] else ():
        target = python / path
        if not target.parent.exists():
            skipped.append(path)
            continue
        # A compiled file can look as new as the source that replaces it.
        old = [*target.parent.glob(f"__pycache__/{target.stem}.*.pyc")]
        if letter == "D":
            old += [target, target.with_suffix(".pyc")]
        for file in old:
            file.unlink(missing_ok=True)
        if letter != "D":
            shutil.copyfile(version / "files" / path, target)
    (version / "skipped.json").write_text(json.dumps(skipped))


if __name__ == "__main__":
    main(*sys.argv[1:])
