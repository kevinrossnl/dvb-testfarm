# SPDX-License-Identifier: GPL-2.0-or-later
"""A receiver with more than one image, in a directory. It really runs the scripts."""

import gzip
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from dvb_testfarm import lock as lock_module
from dvb_testfarm.config import parse_config
from dvb_testfarm.modules import multiboot, power
from dvb_testfarm.places.base import build_places
from dvb_testfarm.secrets import SecretStore

HERE = Path(__file__).resolve().parent


def borrow(name, path):
    spec = importlib.util.spec_from_file_location(name, HERE.parent / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


single = borrow("receiver_conftest", "receiver/conftest.py")
receiver, keys, ssh = single.receiver, single.keys, single.ssh
ADDRESS, ENIGMA2 = single.ADDRESS, single.ENIGMA2

LINE = "kernel={kernel} root=/dev/mmcblk0p4 rootsubdir=linuxrootfs{slot}"
IMAGES = {"0": "example", "1": "other", "2": "third"}
DISKSTATS = (
    " 179 0 mmcblk0 5 0 5 5 5 0 500 5 0 5 5\n   8 0 sda 5 0 5 5 5 0 700 5 0 5 5\n"
    "   7 0 loop0 5 0 5 5 5 0 900 5 1 5 5\n"
)


@pytest.fixture
def farm(pytester):
    return borrow("core_conftest", "core/conftest.py").Farm(pytester)


class Multi:
    """Everything that a test does to the receiver from the outside."""

    def __init__(self, receiver):
        self.receiver = receiver
        self.home, self.root = receiver.home, receiver.root
        r = receiver
        r.file("boot/STARTUP", LINE.format(kernel="/zImage", slot=0))
        r.file("boot/STARTUP_RECOVERY", LINE.format(kernel="/zImage", slot=0))
        for slot in "12":
            line = LINE.format(kernel=f"/linuxrootfs{slot}/zImage", slot=slot)
            r.file(f"boot/STARTUP_{slot}", line)
        r.file("boot/STARTUP_2.bak", "left behind\n")
        (self.root / "boot/STARTUP.cpio.gz").write_bytes(gzip.compress(b"\0rm STARTUP_ONCE\0"))
        r.file("boot/zImage", "kernel of the default image")
        r.file(
            "proc/cmdline", "kexec=1 rootwait rw " + LINE.format(kernel="/zImage", slot=0) + "\n"
        )
        r.file("proc/diskstats", DISKSTATS)
        r.file(
            "proc/mounts",
            "/dev/mmcblk0p4 / ext4 rw 0 0\n/dev/mmcblk0p4 /boot ext4 rw 0 0\n"
            "tmpfs /tmp tmpfs rw 0 0\n/dev/sda1 /media/hdd ext4 rw 0 0\n",
        )
        r.file("etc/hostkey", "RECEIVERKEY")
        r.file("etc/dropbear/dropbear_rsa_host_key", "ssh-rsa RECEIVERKEY")
        for slot in "12":
            folder = self.root / f"boot/linuxrootfs{slot}"
            for name in ("etc", "usr", "home", "var"):
                shutil.copytree(self.root / name, folder / name)
            key = f"AAAAKEY{slot}"
            (folder / "etc/hostkey").write_text(key)
            (folder / "etc/dropbear/dropbear_rsa_host_key").write_text(f"ssh-rsa {key} root@x")
            (folder / "etc/dropbear/authorized_keys").write_text("ssh-ed25519 AAAALOGIN me\n")
            (folder / "usr/lib/enigma.info").write_text(
                f"distro='{IMAGES[slot]}'\nimageversion='{slot}.0'\n"
            )
            (folder / "zImage").write_text(f"kernel {slot}")
        (self.home / "default").mkdir()
        (self.home / "boot.json").write_text(
            json.dumps(
                {
                    "running": "0",
                    "root_of": "0",
                    "starts": 0,
                    "slots_started": [],
                    "hangs": [],
                    "cannot_restart": [],
                    "keeps_once": 0,
                }
            )
        )
        comm = self.root / f"proc/{ENIGMA2}/comm"
        r.program(
            "init", f'case $1 in 4) echo stopped >"{comm}" ;; 3) echo enigma2 >"{comm}" ;; esac'
        )
        boot = (
            f'echo enigma2 >"{comm}"; "{sys.executable}" -S "{HERE / "fake_boot.py"}" "{self.home}"'
        )
        r.program("reboot", f"{boot} reboot")
        r.program("dropbearkey", 'echo "Public key portion is:"; cat "$3"; echo "Fingerprint: x"')

    @property
    def boot(self):
        return json.loads((self.home / "boot.json").read_text())

    def set(self, **values):
        (self.home / "boot.json").write_text(json.dumps({**self.boot, **values}))

    def power_cut(self):
        """The power goes away and comes back."""
        subprocess.run(
            [sys.executable, "-S", HERE / "fake_boot.py", self.home, "power"], check=True
        )

    @property
    def running(self):
        return self.boot["running"]

    @property
    def note(self):
        return self.root / "media/hdd/dvb-testfarm.start"

    @property
    def once(self):
        return self.root / "boot/STARTUP_ONCE"

    def startup(self):
        """The bytes and the times of the files that choose an image."""
        return {
            path.name: (path.read_bytes(), path.stat().st_mtime_ns, path.stat().st_ino)
            for path in (self.root / "boot").glob("STARTUP*")
        }


@pytest.fixture
def multi(receiver, keys):
    (keys / "login.pub").write_text("ssh-ed25519 AAAALOGIN me@example.com\n")
    with (keys / "known_hosts").open("a") as file:
        file.write(f"{ADDRESS} ssh-rsa AAAAKEY1\n{ADDRESS} ssh-rsa AAAAKEY2\n")
    return Multi(receiver)


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(lock_module, "POLL", 0.1)
    monkeypatch.setattr(multiboot, "PAUSE", 0.1)
    monkeypatch.setattr(multiboot, "RESTART", multiboot.RESTART.replace("sleep 1;", "sleep 0.1;"))
    monkeypatch.setattr(multiboot, "WAKE", multiboot.WAKE.replace("sleep 5", "sleep 0.1"))
    monkeypatch.setattr(power, "WRITING", power.WRITING.replace("sleep 3", "sleep 0.1"))
    monkeypatch.setattr(power, "PAUSE", 0.05)
    monkeypatch.setattr(power, "OFF_SECONDS", 0)
    monkeypatch.setattr(power, "QUIET_LIMIT", 0.5)
    monkeypatch.setattr(power, "LOST_LIMIT", 0.3)


@pytest.fixture
def devices(keys, tmp_path):
    """The content of devices.yaml. `computer` stands for one with its own disk."""

    def make(computer="alice", settings=None, enable=(), **fields):
        return {
            "enable": list(enable),
            "devices": {
                "test-receiver": {
                    "kind": "multiboot-receiver",
                    "address": ADDRESS,
                    "role": "free",
                    "impact": "disruptive",
                    "max_wait": 0,
                    **fields,
                    "settings": {
                        "key_file": str(keys / "login"),
                        "known_hosts": str(keys / "known_hosts"),
                        "lock_dir": "/media/hdd",
                        "owner": computer,
                        "work_dir": str(tmp_path / f"work of {computer}"),
                        "test_slots": [1],
                        "allow_new_kernel": True,
                        "start_minutes": 1,
                        **(settings or {}),
                    },
                }
            },
        }

    return make


@pytest.fixture
def place(devices, multi, fast, monkeypatch):
    # OpenWebif is not there; the tests that need it say what it answers.
    monkeypatch.setattr(multiboot.MultibootReceiver, "_asleep", lambda self: None)

    def make(*arguments, **more):
        config = parse_config(devices(*arguments, **more))
        kinds = {"multiboot-receiver": multiboot.MultibootReceiver}
        (place,) = build_places(config, kinds, SecretStore({"PLUG_TOKEN": "hunter2token"}))
        return place

    return make
