# SPDX-License-Identifier: GPL-2.0-or-later
"""A project with the pretended docker of tests/pc."""

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest


def load(path):
    """Import a file by its path: there is more than one conftest.py."""
    spec = importlib.util.spec_from_file_location(f"loaded_{path.parent.name}_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pc_tests = load(Path(__file__).resolve().parents[1] / "pc/conftest.py")
pc, answer = pc_tests.pc, pc_tests.answer
build_tests = load(Path(__file__).resolve().parents[1] / "build/conftest.py")


class Project(build_tests.Project):
    """A project in which enigma2 has a history, of versions 0, 1, 2 and so on."""

    def __init__(self, pytester, monkeypatch):
        super().__init__(pytester, monkeypatch)
        docker = self.path / "programs/docker"
        script = Path(__file__).resolve().parent / "docker_with_versions.py"
        docker.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')

    @staticmethod
    def commit(number):
        return f"{number:02}" * 20

    def history(self, count, needs_build=()):
        """Make this many versions; Python can be placed on a build for all but some."""
        self.count = count
        hashes = [self.commit(number) for number in range(count)]
        history = [[one, "2026-12-01", f"Title {number}"] for number, one in enumerate(hashes)]
        (self.home / "history.json").write_text(json.dumps(history))
        answers = {
            one: answer(one, needs_build=["lib/a.cpp"] if number in needs_build else [])
            for number, one in enumerate(hashes)
        }
        self.commits({**answers, hashes[0][:7]: answers[hashes[0]]})

    def search(self, test, *options, span=None):
        path = self.pytester.makepyfile(
            "import pytest\nfrom dvb_testfarm.replay import control\n" + test
        )
        span = span or f"{self.commit(0)[:7]}..{self.commit(self.count - 1)[:7]}"
        command = [sys.executable, "-m", "dvb_testfarm.search", span, path, "--dut-repeat=0"]
        return self.pytester.run(*command, *options)


@pytest.fixture
def versions(pytester, monkeypatch):
    if sys.platform == "win32" or not shutil.which("timeout"):
        pytest.skip("the pretended docker needs a POSIX system with coreutils")
    return Project(pytester, monkeypatch)
