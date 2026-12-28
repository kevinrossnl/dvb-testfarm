# SPDX-License-Identifier: GPL-2.0-or-later
"""Every test file is listed with its origin, and is the file that was listed."""

import hashlib
import re
from pathlib import Path

from dvb_testfarm.services import media

FOLDER = Path(__file__).resolve().parents[2] / "media"


def test_checksums():
    listed = re.findall(r"^([0-9a-f]{64})  (\S+)$", (FOLDER / "README.md").read_text(), re.M)
    files = {path.name for path in FOLDER.iterdir()} - {"README.md", "make.py"}

    assert {name for _, name in listed} == files
    for checksum, name in listed:
        assert hashlib.sha256(media(name).read_bytes()).hexdigest() == checksum, name


def test_every_file_is_packed_for_who_has_no_clone():
    packed = (FOLDER.parent / "pyproject.toml").read_text()
    paths = [path for path in FOLDER.iterdir() if path.name not in ("README.md", "make.py")]
    paths += [path for path in FOLDER.parent.glob("docker/services/**/*") if path.is_file()]

    for path in paths:
        if "__pycache__" not in path.parts:
            assert f'"{path.relative_to(FOLDER.parent).as_posix()}"' in packed
