# SPDX-License-Identifier: GPL-2.0-or-later
"""Put the Python files of another commit in the installation, before enigma2 starts.

Usage: place.py VERSION ROOT

VERSION is the output of changes.py. Without it the build stays as it is. Files
of a plugin that this build does not contain are skipped, and listed.
"""

import json
import shutil
import sys
from pathlib import Path


def main(version, root):
    version, python = Path(version), Path(root, "usr/lib/enigma2/python")
    if not version.exists():
        return
    skipped = []
    for path, letter in json.loads((version / "version.json").read_text())["python"].items():
        target = python / path
        if not (target.parent if letter == "A" else target).exists():
            skipped.append(path)
            continue
        # Python may take an old compiled file for the new one if size and time agree.
        for compiled in target.parent.glob(f"__pycache__/{target.stem}.*.pyc"):
            compiled.unlink()
        if letter == "D":
            target.unlink()
        else:
            shutil.copyfile(version / "files" / path, target)
    (version / "skipped.json").write_text(json.dumps(skipped))


if __name__ == "__main__":
    main(*sys.argv[1:])
