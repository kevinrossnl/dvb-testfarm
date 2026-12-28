# SPDX-License-Identifier: GPL-2.0-or-later
"""A docker that only pretends."""

import json
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE.parents[1] / "docker/services"))  # what runs in the containers


class Docker:
    def __init__(self, home):
        self.home = home

    def answer(self, **answers):
        (self.home / "answers.json").write_text(json.dumps(answers))

    def fail(self, **commands):
        (self.home / "fail.json").write_text(json.dumps(commands))

    @property
    def journal(self):
        path = self.home / "journal.txt"
        return path.read_text().splitlines() if path.exists() else []

    def calls(self, command):
        return [line for line in self.journal if line.split()[0] == command]

    @property
    def containers(self):
        return list((self.home / "containers").iterdir())


@pytest.fixture
def docker(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("the pretended docker needs a POSIX system")
    home, programs = tmp_path / "docker-home", tmp_path / "programs"
    (home / "containers").mkdir(parents=True)
    programs.mkdir()
    program = programs / "docker"
    program.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{HERE / "fake_docker.py"}" "$@"\n')
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_DOCKER", str(home))
    return Docker(home)
