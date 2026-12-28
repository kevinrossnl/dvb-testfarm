# SPDX-License-Identifier: GPL-2.0-or-later
"""Two receivers that exist in directories, and libraries that go in front of the C library."""

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from receiver.conftest import Receiver

RECIPES = Path(__file__).resolve().parents[2] / "docker/pc"
FAKE_SSH = Path(__file__).resolve().parents[1] / "receiver/fake_ssh.py"
ADDRESSES = ("192.0.2.10", "192.0.2.11")

# One program that acts as ssh, for more than one receiver: the address says which.
SSH = """#!/bin/sh
for word; do
  case $word in 192.0.2.*) address=$word ;; esac
done
FAKE_RECEIVER={folder}/$address exec "{python}" -S "{fake}" "$@"
"""
# The lock needs a `mkdir` that lets only one of two succeed, as those of busybox and GNU do.
# The one of newer Ubuntu (uutils 0.10) sometimes lets both.
MKDIR = """exec "{python}" -S -c 'import os, sys; os.mkdir(sys.argv[1])' "$1" """
# The clock of the receiver: a file that `date -s` changes.
DATE = 'if [ "$1" = -s ]; then echo "${{2#@}}" >"{file}"; else cat "{file}"; fi'


@pytest.fixture
def receivers(tmp_path, monkeypatch):
    """Two receivers, by address. The same login key and host key fit both."""
    folder = tmp_path / "receivers"
    made = {}
    for address in ADDRESSES:
        home = folder / address
        home.mkdir(parents=True)
        made[address] = Receiver(home)
        made[address].program("date", DATE.format(file=home / "date"))
        made[address].program("mkdir", MKDIR.format(python=sys.executable))
    keys = tmp_path / "keys"
    keys.mkdir()
    (keys / "login").write_text("LOGINKEY")
    (keys / "known_hosts").write_text(
        "".join(f"{address} ssh-ed25519 RECEIVERKEY\n" for address in ADDRESSES)
    )
    program = tmp_path / "bin/ssh"
    program.parent.mkdir()
    program.write_text(SSH.format(folder=folder, python=sys.executable, fake=FAKE_SSH))
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(program.parent), prepend=":")
    monkeypatch.setenv("FAKE_SHELL", json.dumps(["sh"]))
    monkeypatch.setenv("FAKE_PATH", "/usr/bin:/bin")
    yield made
    for receiver in made.values():
        for process in receiver.processes():
            with contextlib.suppress(ProcessLookupError):
                os.kill(process, signal.SIGKILL)


@pytest.fixture
def device(tmp_path):
    """Return the description of a receiver for devices.yaml. `owner` has a disk of its own."""

    def make(address, owner="alice", **fields):
        return {
            "kind": "receiver",
            "address": address,
            "role": "free",
            **fields,
            "settings": {
                "key_file": str(tmp_path / "keys/login"),
                "known_hosts": str(tmp_path / "keys/known_hosts"),
                "lock_dir": "/media/hdd",
                "owner": owner,
                "work_dir": str(tmp_path / f"work of {owner}"),
            },
        }

    return make


@pytest.fixture
def library(tmp_path):
    """Build a library of docker/pc and return a function that runs Python with it."""

    def build(source, state):
        if sys.platform != "linux" or not shutil.which("gcc"):
            pytest.skip("needs Linux and gcc")
        target = tmp_path / "library.so"
        subprocess.run(
            ["gcc", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC", f'-DSTATE="{state}"']
            + ["-o", target, RECIPES / source],
            check=True,
        )

        def run(code, **options):
            return subprocess.run(
                [sys.executable, "-c", code],
                env={**os.environ, "LD_PRELOAD": str(target)},
                capture_output=True,
                text=True,
                timeout=60,
                **options,
            )

        return run

    return build
