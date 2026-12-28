# SPDX-License-Identifier: GPL-2.0-or-later
"""A project with an image, and a docker that only pretends."""

import json
import os
import shutil
import sys
import zipfile
from pathlib import Path

import pytest
from image_files import INFO, root_file_system

HERE = Path(__file__).resolve().parent


class Image:
    """A project with one device of the kind image, and the pretended docker."""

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
        self.answers(info=INFO)
        self.file = self.path / "example_usb.zip"
        self.zip({"example/rootfs.tar.bz2": root_file_system()})
        self.settings()

    def answers(self, **answers):
        """Set what the pretended docker says: info, commits, and commands that fail."""
        path = self.home / "answers.json"
        old = json.loads(path.read_text()) if path.exists() else {}
        path.write_text(json.dumps({**old, **answers}))

    def zip(self, files):
        with zipfile.ZipFile(self.file, "w") as archive:
            for name, content in files.items():
                archive.writestr(name, content)

    def settings(self, **settings):
        settings = {"file": str(self.file), "name": "example", **settings}
        settings = {name: value for name, value in settings.items() if value is not None}
        device = {"kind": "image", "impact": "reversible", "settings": settings}
        (self.path / "devices.yaml").write_text(json.dumps({"devices": {"image": device}}))

    def run(self, test, *options):
        self.pytester.makepyfile("import pytest\n" + test)
        return self.pytester.runpytest_subprocess(
            "--dut-repeat=0", "--dut-impact=reversible", *options
        )

    def calls(self, command):
        path = self.home / "journal.txt"
        lines = path.read_text().splitlines() if path.exists() else []
        return [line for line in lines if line.startswith(f"{command} ")]

    @property
    def containers(self):
        return [path.name for path in (self.home / "containers").iterdir()]


@pytest.fixture
def image(pytester, monkeypatch):
    if sys.platform == "win32" or not shutil.which("timeout"):
        pytest.skip("the pretended docker needs a POSIX system with coreutils")
    return Image(pytester, monkeypatch)
