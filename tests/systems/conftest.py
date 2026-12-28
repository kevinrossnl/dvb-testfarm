# SPDX-License-Identifier: GPL-2.0-or-later
"""A receiver in a directory that runs `lantern`, and has nothing of enigma2."""

import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from receiver import conftest as plain
from receiver.conftest import keys  # noqa: F401 - a fixture

from dvb_testfarm import health, systems
from dvb_testfarm.config import parse_config
from dvb_testfarm.connect.ssh import Ssh
from dvb_testfarm.places.base import Visit, build_places, load_kinds
from dvb_testfarm.secrets import SecretStore
from dvb_testfarm.wait import wait_until

HERE = Path(__file__).parent
CONTROL = """\
folder={root}/proc/777
case $1 in
  start) mkdir -p $folder
    echo "777 (lanternd) S 1 1 1 0 -1 0 0 0 0 0 0 0 0 0 0 0 0 0 2000 0 0" >$folder/stat
    count=$(sed -n 's/^starts=//p' {root}/etc/lantern/lantern.conf)
    sed -i "s/^starts=.*/starts=$((count + 1))/" {root}/etc/lantern/lantern.conf
    rm -f {root}/tmp/asleep
    echo lanternd >$folder/comm ;;
  stop) rm -f $folder/comm $folder/stat ;;
  sleep) touch {root}/tmp/asleep ;;
  wake) rm -f {root}/tmp/asleep ;;
  asleep) [ -e {root}/tmp/asleep ] ;;
  lock) shift; echo "$*" >{root}/etc/lantern/lock; set -- lock ;;
  locked) [ -e {root}/etc/lantern/lock ] ;;
esac
code=$?
echo "$1" >>{home}/control
exit $code
"""


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """`lantern` as a package of somebody else, on this computer."""
    info = tmp_path / "site/lantern-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: lantern\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text(
        f"[{systems.GROUP}]\nlantern = systems.lantern:Lantern\n"
    )
    monkeypatch.syspath_prepend(info.parent)
    return info.parent


@pytest.fixture(params=["sh", "busybox"])
def receiver(request, tmp_path, monkeypatch):
    for receiver in plain.receiver.__wrapped__(request, tmp_path, monkeypatch):
        monkeypatch.setattr(health, "JUST_STARTED", 0)
        root = receiver.root
        for path in ("etc/enigma2", "etc/tuxbox", f"proc/{plain.ENIGMA2}", "home/root/logs"):
            shutil.rmtree(root / path)
        (root / "usr/lib/enigma.info").unlink()
        (root / "etc/image-version").unlink()
        receiver.file("var/lib/opkg/status", "Package: lantern\nVersion: 3\n\n")
        receiver.file("var/lib/misc/.keep", "")
        receiver.file("etc/lantern-release", "3.1\n")
        receiver.file("etc/lantern/lantern.conf", "colour=red\nstarts=4\npassword=hunter2secret\n")
        receiver.file("etc/lantern/channels", "one\ntwo\n")
        receiver.file("etc/lantern/guide.cache", "old\n")
        receiver.file("usr/lib/lantern/glass", "clear\n")
        receiver.file("var/lantern/lantern.log", "old line\n")
        receiver.program("lantern-control", CONTROL.format(root=root, home=receiver.home))
        receiver.program("mount", "exit 1")
        receiver.file("proc/777/stat", "777 (lanternd) S 1 1 1 0 -1 " + "0 " * 13 + "2000 0 0\n")
        receiver.file("proc/777/comm", "lanternd\n")
        yield receiver


@pytest.fixture
def scripts(monkeypatch):
    """Every script that goes to the receiver."""
    sent, call = [], Ssh.call

    def spy(self, script, timeout=30):
        sent.append(script)
        return call(self, script, timeout)

    monkeypatch.setattr(Ssh, "call", spy)
    return sent


@pytest.fixture
def config(keys, tmp_path):  # noqa: F811
    def make(settings=None, enable=("lantern",), **fields):
        return parse_config(
            {
                "enable": list(enable),
                "devices": {
                    "test-receiver": {
                        "kind": "receiver",
                        "system": "lantern",
                        "address": plain.ADDRESS,
                        "role": "free",
                        "impact": "reversible",
                        "max_wait": 0,
                        "settings": {
                            "key_file": str(keys / "login"),
                            "known_hosts": str(keys / "known_hosts"),
                            "lock_dir": "/media/hdd",
                            "work_dir": str(tmp_path / "work"),
                            **(settings or {}),
                        },
                        **fields,
                    }
                },
            }
        )

    return make


@pytest.fixture
def place(installed, config):
    def make(*arguments, **more):
        devices = config(*arguments, **more)
        (place,) = build_places(devices, load_kinds(devices), SecretStore({}))
        return place

    return make


@pytest.fixture
def visit():
    def make(place, needs):
        return Visit(place, needs, "test_it", print, lambda title, text: print(title, text))

    return make


# A receiver with Neutrino

SATELLITES = """\
<?xml version="1.0" encoding="UTF-8"?>
<satellites>
\t<sat name="Example East" flags="1" position="192">
\t\t<transponder frequency="11494000" symbol_rate="22000000" polarization="0" fec_inner="3" \
system="1" modulation="2" />
\t</sat>
\t<sat name="Example West" flags="1" position="-8">
\t\t<transponder frequency="12000000" symbol_rate="27500000" polarization="1" fec_inner="0" \
system="0" modulation="0" />
\t</sat>
</satellites>
"""
OF_NEUTRINO = {
    ".version": (
        "distro=NI\nimagename=Example-Image\nimageversion=2026.1\nversion=2202601010000000\n"
        "describe=NI-2026.1-g0abcdef\nbox_model=example\n"
    ),
    "usr/bin/neutrino": "the program",
    "usr/share/tuxbox/neutrino/lcdd/example": "a picture",
    "var/tuxbox/plugins/example.lua": "-- a plugin\n",
    "var/tuxbox/config/neutrino.conf": (
        "language=english\nstarts=4\nexample_password=hunter2secret\n"
    ),
    "var/tuxbox/config/timerd.conf": "EXTRA_TIME_END=600\nEXTRA_TIME_START=0\n",
    "var/tuxbox/config/satellites.xml": SATELLITES,
    "var/tuxbox/config/cables.xml": "<cables/>\n",
    "var/tuxbox/config/zapit/zapit.conf": "lastChannelTV=1\n",
    "var/tuxbox/config/zapit/frontend.conf": (
        "fe0_position_-8=-8,1,0\nfe0_position_192=192,0,0\nfe1_position_3841=3841,0,0\nfe0_satellites=-8,192\n"
    ),
    "var/tuxbox/config/zapit/services.xml": (
        '<zapit api="4">\n\t<sat name="Example East" position="192">\n\t</sat>\n</zapit>\n'
    ),
}


def neutrino_runs(root):
    return any(path.read_text() == "neutrino\n" for path in root.glob("proc/[0-9]*/comm"))


def start_neutrino(receiver):
    """Start it as `init` does: not from a login, and with the home of the receiver."""
    root, notes = receiver.root, receiver.home / "neutrino-notes"
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        port = taken.getsockname()[1]
    receiver.file("var/tuxbox/config/nhttpd.conf", f"WebsiteMain.port={port}\n")
    script = receiver.file(
        "etc/init.d/start_neutrino",
        f'#!/bin/sh\nexec "{sys.executable}" -S "{HERE / "fake_neutrino.py"}" start "{root}"\n',
    )
    script.chmod(0o755)
    subprocess.Popen(
        [script],
        env={"PATH": "/usr/bin:/bin", "HOME": str(root / "home/root")},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        start_new_session=True,
    )
    wait_until(lambda: notes.exists() and neutrino_runs(root), 20, "the pretended Neutrino")
    receiver.notes = lambda: notes.read_text().splitlines()


@pytest.fixture(params=["sh", "busybox"])
def neutrino(request, tmp_path, monkeypatch):
    """A receiver that runs a Neutrino that pretends, and has nothing of enigma2."""
    if request.param == "sh" and not shutil.which("wget"):
        pytest.skip("wget is not installed")
    for receiver in plain.receiver.__wrapped__(request, tmp_path, monkeypatch):
        monkeypatch.setattr(health, "JUST_STARTED", 0)
        root = receiver.root
        for path in ("etc/enigma2", "etc/tuxbox", f"proc/{plain.ENIGMA2}", "home/root/logs"):
            shutil.rmtree(root / path)
        for path in ("usr/lib/enigma.info", "etc/image-version", "var/lib/opkg/status"):
            (root / path).unlink()
        receiver.file("var/lib/misc/.keep", "")
        receiver.program("mount", "exit 1")
        for path, text in OF_NEUTRINO.items():
            receiver.file(path, text)
        start_neutrino(receiver)
        yield receiver


@pytest.fixture
def neutrino_place(place):
    return lambda **more: place(enable=(), system="neutrino", **more)
