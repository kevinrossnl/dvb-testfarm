# SPDX-License-Identifier: GPL-2.0-or-later
"""The Python files of another commit get their place before enigma2 starts."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "docker/pc/place.py"


@pytest.fixture
def place(tmp_path):
    version, python = tmp_path / "version", tmp_path / "root/usr/lib/enigma2/python"
    (python / "Tools/__pycache__").mkdir(parents=True)
    (python / "Tools/Old.py").write_text("old")
    for name in ("Old.cpython-313.pyc", "Old.cpython-313.opt-1.pyc", "Older.cpython-313.pyc"):
        (python / "Tools/__pycache__" / name).write_text("compiled")

    def run(files, letters):
        for name, content in files.items():
            path = version / "files" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        if letters:
            version.mkdir(exist_ok=True)
            (version / "version.json").write_text(json.dumps({"python": letters}))
        subprocess.run([sys.executable, "-I", SCRIPT, version, tmp_path / "root"], check=True)
        return {
            str(path.relative_to(python)): path.read_text()
            for path in python.rglob("*")
            if path.is_file()
        }

    run.skipped = lambda: json.loads((version / "skipped.json").read_text())
    return run


def test_changed_file_and_its_compiled_versions(place):
    after = place({"Tools/Old.py": "new"}, {"Tools/Old.py": "M"})

    assert after == {"Tools/Old.py": "new", "Tools/__pycache__/Older.cpython-313.pyc": "compiled"}
    assert place.skipped() == []


def test_new_and_removed_file(place):
    after = place({"Tools/New.py": "new"}, {"Tools/New.py": "A", "Tools/Old.py": "D"})

    assert after == {"Tools/New.py": "new", "Tools/__pycache__/Older.cpython-313.pyc": "compiled"}


def test_plugin_that_was_not_built(place):
    files = {"Plugins/Other/plugin.py": "new", "Plugins/Other/more.py": "new"}

    after = place(files, {"Plugins/Other/plugin.py": "M", "Plugins/Other/more.py": "A"})

    assert not any(name.startswith("Plugins") for name in after)
    assert place.skipped() == list(files)


def test_the_build_itself(place):
    assert place({}, {})["Tools/Old.py"] == "old"
