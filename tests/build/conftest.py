# SPDX-License-Identifier: GPL-2.0-or-later
"""A project with a pc place that may build, and a docker that only pretends."""

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def load(path):
    """Import a file by its path: there is more than one conftest.py."""
    spec = importlib.util.spec_from_file_location(f"loaded_{path.parent.name}_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pc_tests = load(HERE.parent / "pc/conftest.py")


class Project(pc_tests.Pc):
    BEFORE, AFTER = pc_tests.BEFORE, pc_tests.AFTER

    def __init__(self, pytester, monkeypatch):
        super().__init__(pytester, monkeypatch)
        docker = self.path / "programs/docker"
        script = HERE / "docker_that_builds.py"
        docker.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        monkeypatch.setenv("XDG_CACHE_HOME", str(self.path / "cache"))
        self.commits(
            {
                "2222222^": pc_tests.answer(self.BEFORE, needs_build=["lib/gdi/epng.cpp"]),
                "2222222": pc_tests.answer(self.AFTER, needs_build=["lib/gdi/epng.cpp"]),
            }
        )
        self.settings(build=True)

    def broken(self, **logs):
        (self.home / "broken.json").write_text(json.dumps(logs))

    @property
    def builds(self):
        folder = self.path / "cache/dvb-testfarm/builds"
        return sorted(path.name for path in folder.glob("*.tar.gz"))

    @property
    def folder(self):
        return self.path / "cache/dvb-testfarm/builds"


@pytest.fixture
def pc(pytester, monkeypatch):
    if sys.platform == "win32" or not shutil.which("timeout"):
        pytest.skip("the pretended docker needs a POSIX system with coreutils")
    return Project(pytester, monkeypatch)
