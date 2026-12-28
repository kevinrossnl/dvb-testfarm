# SPDX-License-Identifier: GPL-2.0-or-later
"""The pretended pc and image, and the repository of somebody who makes a plugin."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]
sys.path += [str(TESTS), str(TESTS / "image")]  # image_files, which its conftest needs

from pc.conftest import pc  # noqa: E402, F401 - a fixture

HOME = "usr/lib/enigma2/python/Plugins/Extensions/Example"


class Repository:
    """A repository with a plugin in the folder `src`."""

    def __init__(self, path):
        self.path = path
        path.mkdir()
        self.git("init", "--quiet", "--initial-branch=main")

    def git(self, *command):
        identity = ["-c", "user.name=nobody", "-c", "user.email=nobody@example.com"]
        done = subprocess.run(
            ["git", *identity, "-c", "commit.gpgsign=false", *command],
            cwd=self.path,
            check=True,
            capture_output=True,
            text=True,
        )
        return done.stdout.strip()

    def write(self, **files):
        for name, text in files.items():
            path = self.path / "src" / f"{name}.py"
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)

    def commit(self, **files):
        self.write(**files)
        self.git("add", ".")
        self.git("commit", "--quiet", "--message=change")
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def repository(tmp_path):
    return Repository(tmp_path / "my-plugin")


def device(kind, repository, **settings):
    more = {"plugin": str(repository.path / "src"), "plugin_at": "Extensions/Example"}
    settings = {**more, **settings}
    settings = {name: value for name, value in settings.items() if value is not None}
    return {"kind": kind, "impact": "reversible", "settings": settings}


def write_devices(path, **devices):
    (path / "devices.yaml").write_text(json.dumps({"devices": devices}))
