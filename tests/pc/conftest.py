# SPDX-License-Identifier: GPL-2.0-or-later
"""Projects with a pc place, and a docker that only pretends."""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
BUILD = "b" * 40
BEFORE, AFTER = "1" * 40, "2" * 40


def answer(commit, **more):
    """Return what changes.py says about a commit that fits the build."""
    return {
        "commit": commit,
        "build": BUILD,
        "python": {"skin.py": "M"},
        "left_out": ["po/nl.po"],
        "needs_build": [],
        **more,
    }


class Pc:
    """A project with one device of the kind pc, and the pretended docker."""

    def __init__(self, pytester, monkeypatch):
        self.pytester = pytester
        self.path = pytester.path
        self.home = pytester.mkdir("docker-home")
        (self.home / "images").mkdir()
        (self.home / "containers").mkdir()
        programs = pytester.mkdir("programs")
        docker = programs / "docker"
        docker.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{HERE / "fake_docker.py"}" "$@"\n')
        docker.chmod(0o755)
        monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("FAKE_DOCKER", str(self.home))
        self.commits({"2222222^": answer(BEFORE), "2222222": answer(AFTER)})
        self.settings()

    def commits(self, commits):
        (self.home / "commits.json").write_text(json.dumps(commits))

    def plugin_commits(self, commits):
        (self.home / "plugins.json").write_text(json.dumps(commits))

    def fail(self, **commands):
        (self.home / "fail.json").write_text(json.dumps(commands))

    def settings(self, **settings):
        settings = {"builds": [BUILD], "name": "example", **settings}
        self.devices(pc={"kind": "pc", "settings": settings})

    def devices(self, **devices):
        (self.path / "devices.yaml").write_text(json.dumps({"devices": devices}))

    def run(self, test, *options):
        self.pytester.makepyfile("import pytest\n" + test)
        return self.pytester.runpytest_subprocess("--dut-repeat=0", *options)

    def replay(self, test, *options, commit="2222222"):
        path = self.pytester.makepyfile(
            "import pytest\nfrom dvb_testfarm.replay import control\n" + test
        )
        return self.pytester.run(
            sys.executable, "-m", "dvb_testfarm.replay", commit, path, "--dut-repeat=0", *options
        )

    @property
    def journal(self):
        path = self.home / "journal.txt"
        return path.read_text().splitlines() if path.exists() else []

    def calls(self, command):
        return [line for line in self.journal if line.split()[0] == command]

    @property
    def containers(self):
        return [path.name for path in (self.home / "containers").iterdir()]


@pytest.fixture
def pc(pytester, monkeypatch):
    if sys.platform == "win32" or not shutil.which("timeout"):
        pytest.skip("the pretended docker needs a POSIX system with coreutils")
    return Pc(pytester, monkeypatch)
