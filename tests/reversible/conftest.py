# SPDX-License-Identifier: GPL-2.0-or-later
"""The receiver in a directory, with an enigma2 that can stop and start."""

import json
import math
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from receiver import conftest as safe
from receiver.conftest import keys, ssh  # noqa: F401 - fixtures

from dvb_testfarm import health
from dvb_testfarm.config import parse_config
from dvb_testfarm.connect.openwebif import Answer
from dvb_testfarm.places.base import Visit, build_places
from dvb_testfarm.places.receiver import ReceiverPlace
from dvb_testfarm.secrets import SecretStore
from dvb_testfarm.systems import enigma2 as module

FAKE = Path(__file__).with_name("fake_enigma2.py")
CRON = 4_999_400  # the number of its process; no real one can have it, so `kill` is harmless

# A copy over a file: writing goes to the copy, and the file stays as it is below it.
MOUNT = """\
[ "$1" = --bind ] || exit 1
mv "$3" "$3.below" && ln "$2" "$3" && echo "/dev/root $3 ext4 rw 0 0" >>"{root}/proc/mounts"
"""
UMOUNT = """\
grep -v " $1 " "{root}/proc/mounts" >"{root}/proc/mounts.new"
cat "{root}/proc/mounts.new" >"{root}/proc/mounts"; rm "{root}/proc/mounts.new"
rm "$1" && mv "$1.below" "$1"
"""
CROND = """\
#!/bin/sh
echo "$1" >>"{home}/crond"
case $1 in
  start) mkdir -p "{root}/proc/{number}"; echo crond >"{root}/proc/{number}/comm"
    printf '/usr/sbin/crond\\\\000-n\\\\000' >"{root}/proc/{number}/cmdline" ;;
  stop) rm "{root}/proc/{number}/comm" ;;
esac
"""

INPUT = "proc/stb/avs/0/input"


def next_second():
    """Wait until the clock shows another second: the times of files have whole ones."""
    now = time.time()
    time.sleep(math.floor(now) + 1.05 - now)


class Standby:
    """The part of OpenWebif that a round uses itself."""

    def __init__(self, receiver):
        self.receiver = receiver

    def get(self, path, newstate=None):
        assert path == "/api/powerstate"
        if newstate:
            self.receiver.file(INPUT, {"4": "encoder\n", "5": "aux\n"}[newstate])
        asleep = (self.receiver.root / INPUT).read_text() == "aux\n"
        return Answer(200, {}, json.dumps({"instandby": asleep}).encode())


@pytest.fixture(params=["sh", "busybox"])
def safe_receiver(request, monkeypatch):
    # The path of a socket can have about 100 characters; `tmp_path` leaves too little.
    with tempfile.TemporaryDirectory(prefix="dtf") as folder:
        yield from safe.receiver.__wrapped__(request, Path(folder), monkeypatch)


@pytest.fixture
def receiver(safe_receiver, monkeypatch):
    receiver = safe_receiver
    monkeypatch.setattr(health, "JUST_STARTED", 0)
    root, home = receiver.root, receiver.home
    receiver.program("init", f'exec "{sys.executable}" -S "{FAKE}" init "{root}" "$1"')
    receiver.program("mount", MOUNT.format(root=root))
    receiver.program("umount", UMOUNT.format(root=root))
    receiver.file("var/lib/misc/.keep", "")
    receiver.file("etc/network/interfaces", "auto eth0\niface eth0 inet dhcp\n")
    receiver.file("etc/resolv.conf", "nameserver 198.51.100.1\n")
    receiver.file("etc/cron/crontabs/root", "0 3 * * * update\n")
    receiver.file("usr/bin/enigma2", "the enigma2 of the image").chmod(0o755)
    receiver.file("usr/lib/enigma2/python/enigma.pyc", "the enigma.pyc of the image")
    receiver.file("usr/lib/enigma2/python/Components/About.pyc", "About of the image")
    crond = receiver.file("etc/init.d/crond", CROND.format(home=home, root=root, number=CRON))
    crond.chmod(0o755)
    subprocess.run([crond, "start"], check=True)
    (home / "crond").unlink()
    monkeypatch.setattr(module, "OpenWebif", lambda dut, **more: Standby(receiver))
    return receiver


@pytest.fixture
def place(receiver, keys, tmp_path):  # noqa: F811
    def make(computer="alice", **settings):
        config = parse_config(
            {
                "devices": {
                    "test-receiver": {
                        "kind": "receiver",
                        "address": safe.ADDRESS,
                        "role": "free",
                        "impact": "reversible",
                        "max_wait": 0,
                        "settings": {
                            "key_file": str(keys / "login"),
                            "known_hosts": str(keys / "known_hosts"),
                            "lock_dir": "/media/hdd",
                            "owner": computer,
                            "work_dir": str(tmp_path / f"work of {computer}"),
                            **settings,
                        },
                    }
                }
            }
        )
        (place,) = build_places(config, {"receiver": ReceiverPlace}, SecretStore({}))
        return place

    return make


@pytest.fixture
def visit():
    def make(place, needs, name="test_it"):
        return Visit(place, needs, name, print, lambda title, text: print(title, text))

    return make
