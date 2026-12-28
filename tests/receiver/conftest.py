# SPDX-License-Identifier: GPL-2.0-or-later
"""A receiver that exists in a directory, reached through a program that acts as ssh."""

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from dvb_testfarm import lock, wait
from dvb_testfarm.connect.ssh import Ssh

ADDRESS = "192.0.2.10"
ENIGMA2 = 321  # the process number
BOOT = "11111111-aaaa"

SETTINGS = """\
config.misc.startCounter=7
config.misc.nextWakeup=1700000000
config.usage.setup_level=expert
config.plugins.example.password=hunter2secret
config.plugins.example.url=http://somebody:hunter2secret@example.com/
config.ParentalControl.setuppin=4711
"""

FILES = {
    "etc/enigma2/settings": SETTINGS,
    "etc/enigma2/lamedb": "eDVB services /4/\nservices\n",
    "etc/enigma2/bouquets.tv": "#NAME Bouquets (TV)\n",
    "etc/enigma2/userbouquet.favourites.tv": "#NAME Favourites\n#SERVICE 1:0:1:1\n",
    "etc/enigma2/timers.xml": '<?xml version="1.0" ?>\n<timers>\n</timers>\n',
    "etc/enigma2/example/account.token": "hunter2token",
    "etc/enigma2/userbouquet.stream.tv": (
        "#SERVICE 4097:0:1:0:0:0:0:0:0:0:http%3a//example.com/live/somebody/hunter2stream/1\n"
    ),
    "etc/tuxbox/satellites.xml": "<satellites/>\n",
    "etc/hostname": "hiddentv\n",
    "etc/image-version": "version=1.2.3\n",
    "usr/lib/enigma.info": (
        "distro='example'\nimageversion='1.2'\nimagebuild='3'\ndriverdate='20260102'\n"
    ),
    "var/lib/opkg/status": (
        "Package: enigma2\nVersion: 1.2+git100+0abcdef123-r0\n"
        "Status: install ok installed\n\n"
        "Package: example-plugin\nVersion: 5\nStatus: install user installed\n\n"
    ),
    "var/log/messages": "Jan  1 00:00:01 hiddentv user.info kernel: started\n",
    "home/root/logs/Enigma2-debug-1.log": "<     1.000> [Example] old line\n",
    "boot/STARTUP": "boot emmcflash0.kernel 'root=/dev/mmcblk0p3'\n",
    "proc/mounts": (
        "/dev/root / ext4 rw,relatime 0 0\ntmpfs /tmp tmpfs rw 0 0\n"
        "/dev/sda1 /media/hdd ext4 rw,relatime 0 0\n"
        "server:/films /media/net/films nfs rw 0 0\n"
    ),
    "proc/uptime": "5000.25 9000.00\n",
    "proc/cmdline": "root=/dev/mmcblk0p3 rootsubdir=linuxrootfs0\n",
    "proc/sys/kernel/random/boot_id": f"{BOOT}\n",
    "proc/sys/kernel/hostname": "hiddentv\n",
    "proc/net/tcp": "  sl  local_address rem_address   st\n",
    "proc/stb/avs/0/input": "encoder\n",
    "proc/1/comm": "init\n",
    f"proc/{ENIGMA2}/comm": "enigma2\n",
    f"proc/{ENIGMA2}/stat": f"{ENIGMA2} (enigma2) S 1 1 1 0 -1 " + "0 " * 13 + "2000 0 0\n",
}

# Our scripts look once a second whether something is ready, and here it nearly always is at
# once. So the first looks of a script follow each other quickly. After those it is a second
# again: a script gives up after a number of looks, and a busy computer needs that time.
# Whoever stops a script gives it a real second to clean up. Other times are not ours.
SLEEP = """\
[ "$*" = 1 ] && [ "$DVB_TESTFARM_RUN" != dvbtfstop ] || exec "{sleep}" "$@"
looks=0
[ ! -e "{home}/looks.$PPID" ] || read -r looks <"{home}/looks.$PPID"
echo $((looks + 1)) >"{home}/looks.$PPID"
case $looks in 0) set 0.02 ;; 1) set 0.05 ;; 2) set 0.1 ;; 3) set 0.2 ;; 4) set 0.5 ;; esac
exec "{sleep}" "$1"
"""


class Often:
    """The module `time` for `wait_until`: it looks more often, and gives up as late."""

    monotonic = staticmethod(time.monotonic)

    @staticmethod
    def sleep(seconds):
        time.sleep(min(seconds, 0.05))


class Receiver:
    """The receiver as the test sees it: files, clocks and faults."""

    def __init__(self, home):
        self.home = home
        self.root = home / "root"
        for path, text in FILES.items():
            self.file(path, text)
        for folder in ("tmp", "media/hdd/movie", "media/net/films", f"proc/{ENIGMA2}/fd"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        (home / "bin").mkdir()
        self.program("dmesg", 'cat "$FAKE_DMESG"'.replace("$FAKE_DMESG", str(home / "dmesg")))
        self.program("date", f'cat "{home / "date"}"')
        self.program("df", f'cat "{home / "df"}"')
        self.program("sync", ":")
        self.program("sleep", SLEEP.format(sleep=shutil.which("sleep"), home=home))
        (home / "dmesg").write_text("[    1.000000] started\n")
        (home / "df").write_text(
            "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
            "/dev/root 1000000 100000 900000 10% /\n"
        )
        (home / "hostkey").write_text("RECEIVERKEY")
        (home / "login").write_text("LOGINKEY")
        self.set_clock(time.time())

    def program(self, name, script):
        path = self.home / "bin" / name
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)

    def file(self, path, text):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def add(self, path, text):
        with (self.root / path).open("a") as file:
            file.write(text)

    def set_clock(self, now):
        (self.home / "date").write_text(f"{int(now)}\n")

    def set_uptime(self, seconds):
        self.file("proc/uptime", f"{seconds}.25 9.00\n")

    def restart(self):
        self.file("proc/sys/kernel/random/boot_id", "22222222-bbbb\n")
        self.set_uptime(500)

    def record(self, name="movie/20260101 1200 - Example.ts", flags="0100001"):
        link = self.root / f"proc/{ENIGMA2}/fd/42"
        link.symlink_to(self.root / "media/hdd" / name)
        self.file(f"proc/{ENIGMA2}/fdinfo/42", f"pos:\t1\nflags:\t{flags}\n")

    def timer(self, begin, end, **more):
        about = {"repeated": "0", "disabled": "0", "justplay": "0", **more}
        rest = " ".join(f'{name}="{value}"' for name, value in about.items())
        self.file(
            "etc/enigma2/timers.xml",
            '<?xml version="1.0" ?>\n<timers>\n'
            f'<timer begin="{int(begin)}" end="{int(end)}" name="A film &gt; 1" {rest}>\n'
            "</timer>\n</timers>\n",
        )

    def fault(self, name, after=0):
        """`down`: does not answer. `lost`: answers do not come through, `after` some do."""
        (self.home / name).write_text(str(after))

    def repair(self, name):
        (self.home / name).unlink()

    def processes(self):
        """What still runs on the receiver. Everything there has this HOME."""
        found = []
        names = []
        with contextlib.suppress(OSError):
            names = [name for name in os.listdir("/proc") if name.isdigit()]
        # A snapshot of the pids first: a process that ends while we read it
        # raises ProcessLookupError, which we skip per process (not mid-glob).
        for name in names:
            with contextlib.suppress(OSError):
                if f"HOME={self.root}/".encode() in (Path("/proc") / name / "environ").read_bytes():
                    found.append(int(name))
        return found

    @property
    def calls(self):
        path = self.home / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def everything(self):
        """The content of every file, to see that nothing was written."""
        return {
            str(path.relative_to(self.root)): path.read_bytes()
            for path in self.root.rglob("*")
            if path.is_file()
        }


@pytest.fixture(params=["sh", "busybox"])
def receiver(request, tmp_path, monkeypatch):
    home = tmp_path / "receiver"
    home.mkdir()
    shell, path = ["sh"], "/usr/bin:/bin"
    if request.param == "busybox":
        busybox = shutil.which("busybox")
        if not busybox:
            pytest.skip("busybox is not installed")
        tools = tmp_path / "busybox"
        tools.mkdir()
        subprocess.run([busybox, "--install", "-s", tools], check=True)
        # Some are built to take their own `ls` before any other, that of Ubuntu too. Then the
        # programs that pretend here would not run.
        look = ["sh", "-c", "PATH=$1; ls", "sh", str(tools / "look")]
        (tools / "look").mkdir()
        (tools / "look/ls").write_text("#!/bin/sh\necho ours\n")
        (tools / "look/ls").chmod(0o755)
        if subprocess.run([busybox, *look], capture_output=True, text=True).stdout != "ours\n":
            pytest.skip("this busybox takes its own programs before those in PATH")
        # The real path of Python here is that of the receiver there, so give it a place.
        (tools / "python3").symlink_to(os.path.realpath(sys.executable))
        shell, path = [str(tools / "sh")], str(tools)
    program = tmp_path / "bin/ssh"
    program.parent.mkdir()
    fake = Path(__file__).with_name("fake_ssh.py")
    program.write_text(f'#!/bin/sh\nexec "{sys.executable}" -S "{fake}" "$@"\n')
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(program.parent), prepend=":")
    monkeypatch.setenv("FAKE_RECEIVER", str(home))
    monkeypatch.setenv("FAKE_SHELL", json.dumps(shell))
    monkeypatch.setenv("FAKE_PATH", path)
    receiver = Receiver(home)
    # What extends a lock goes on after a test that leaves its lock behind, and minutes later
    # it would do that on the receiver of another test.
    keepers = []

    class Keeper(lock.Keeper):
        def __init__(self, *arguments):
            super().__init__(*arguments)
            keepers.append(self)

    monkeypatch.setattr(lock, "Keeper", Keeper)
    monkeypatch.setattr(wait, "time", Often)
    yield receiver
    for keeper in keepers:
        keeper.stop()
    for process in receiver.processes():
        with contextlib.suppress(ProcessLookupError):
            os.kill(process, signal.SIGKILL)


@pytest.fixture
def keys(tmp_path):
    """The files of the user: a login key and the known host keys."""
    folder = tmp_path / "keys"
    folder.mkdir()
    (folder / "login").write_text("LOGINKEY")
    (folder / "known_hosts").write_text(f"{ADDRESS} ssh-ed25519 RECEIVERKEY\n")
    return folder


@pytest.fixture
def ssh(receiver, keys):
    return Ssh("test-receiver", ADDRESS, keys / "login", keys / "known_hosts")
