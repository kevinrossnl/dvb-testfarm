# SPDX-License-Identifier: GPL-2.0-or-later
"""A receiver that only pretends, as in tests/receiver, with what the set looks at."""

import json

import pytest
from receiver.conftest import ADDRESS, ENIGMA2, keys, receiver  # noqa: F401 - fixtures

INFO = """\
brand='vuplus'
ci=True
distro='example'
displaytype='colorlcd480'
hdmifhdin=False
imageversion='1.2'
kernel='3.14.28'
machinebuild='vusolo4k'
model='vusolo4k'
mtdkernel='mmcblk0p1'
mtdrootfs='mmcblk0p4'
rcname='vu2'
socfamily='bcm7376'
transcoding=True
"""
NIMS = """\
NIM Socket 0:
\tType: DVB-S2
\tName: Example NIM(1234 FBC)
\tFrontend_Device: 0
NIM Socket 1:
\tType: DVB-S2
\tName: Example NIM(1234 FBC)
NIM Socket 2:
\tType:
\tName: N/A
"""
DEVICES = "demux0\\ndvr0\\nvideo0\\nvideo1"


@pytest.fixture
def solo(receiver, keys, tmp_path, monkeypatch):  # noqa: F811
    """A described receiver, with a devices.yaml in the current folder."""

    def drivers(present=True):
        # `ls` is also used for the logs, and /dev is that of this computer.
        answer = f"printf '{DEVICES}\\n'" if present else "exit 1"
        receiver.program("ls", f'case $* in /dev/*) {answer} ;; *) exec /bin/ls "$@" ;; esac')

    receiver.drivers = drivers
    drivers()
    receiver.program("python3.13", "echo 3.13.1")
    receiver.file(f"proc/{ENIGMA2}/maps", "7f00-7f01 r-xp 0 /usr/lib/libpython3.13.so.1.0\n")
    receiver.file("usr/lib/enigma.info", INFO)
    for name in ("menu", "setup", "keymap"):
        receiver.file(f"usr/share/enigma2/{name}.xml", "<menu><item/></menu>\n")
    receiver.file("proc/sys/kernel/osrelease", "3.14.28-1.8\n")
    receiver.file("proc/stb/info/chipset", "7376\n")
    receiver.file("proc/stb/video/videomode", "2160p50\n")
    receiver.file("proc/bus/nim_sockets", NIMS)

    folder = tmp_path / "project"
    folder.mkdir()
    monkeypatch.chdir(folder)
    receiver.device = {
        "kind": "receiver",
        "model": "vusolo4k",
        "address": ADDRESS,
        "role": "free",
        "settings": {
            "key_file": str(keys / "login"),
            "known_hosts": str(keys / "known_hosts"),
            "lock_dir": "/media/hdd",
            "work_dir": str(tmp_path / "work"),
            "owner": "Somebody Special",
        },
    }

    def configure(**fields):
        receiver.device.update(fields)
        text = json.dumps({"devices": {"gamma-tv": receiver.device}})
        (folder / "devices.yaml").write_text(text)

    receiver.configure = configure
    configure()
    return receiver
