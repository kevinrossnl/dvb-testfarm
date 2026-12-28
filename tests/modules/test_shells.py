# SPDX-License-Identifier: GPL-2.0-or-later
"""The scripts for the receiver, in every shell, and small parts without a receiver."""

import subprocess
from importlib.metadata import entry_points

import pytest

from dvb_testfarm.modules import multiboot
from dvb_testfarm.needs import Impact, Needs
from dvb_testfarm.outcome import NoResult
from dvb_testfarm.places.base import Visit

NOTE = "/media/hdd/dvb-testfarm.start"


def test_there_and_back(multi, place):
    before = multi.startup()
    device = place()
    needs = Needs(impact=Impact.DISRUPTIVE, does="Starts a test image")
    round = Visit(device, needs, "test_it", print, print)
    round.start()
    assert multi.running == "1"
    round.finish()

    assert multi.running == "0" and multi.startup() == before
    assert not multi.note.exists()


def test_look(multi, ssh):
    seen = multiboot.look(ssh, NOTE)

    assert seen.at_home and seen.once and seen.note == {}
    assert seen.running == ("/dev/mmcblk0p4", "linuxrootfs0")
    assert seen.slots == {1: "STARTUP_1", 2: "STARTUP_2"}
    assert seen.place(1) == ("/boot/linuxrootfs1", "/boot/linuxrootfs1/zImage")


def test_a_line_between_quotes_and_with_an_end(multi, ssh):
    line = "boot emmcflash0.kernel1 'root=/dev/mmcblk0p5 rootwait'\r\n"
    multi.receiver.file("boot/STARTUP_LINUX_3_BOXMODE_1", line)
    seen = multiboot.look(ssh, NOTE)

    assert seen.slots[3] == "STARTUP_LINUX_3_BOXMODE_1"
    assert seen.place(3) == (None, None)  # not mounted, so not known


def test_inspect(multi, ssh):
    slot = multiboot.inspect(ssh, "/boot/linuxrootfs1", "/boot/linuxrootfs1/zImage", "AAAALOGIN")

    assert (slot.text, slot.image, slot.login) == ("other 1.0", "other", True)
    assert slot.keys == {("ssh-rsa", "AAAAKEY1")}
    assert len(slot.kernel) == 32
    slot = multiboot.inspect(ssh, "/boot/linuxrootfs2", None, "AAAAOTHER")
    assert (slot.login, slot.kernel) == (False, None)
    assert multiboot.inspect(ssh, "/boot/linuxrootfs9", None, "x") is None


def test_a_connection_for_one_start(multi, keys):
    address = "192.0.2.10"
    ssh = multiboot.GuardedSsh("test-receiver", address, keys / "login", keys / "known_hosts")
    ssh.only = ssh.ask("cat /proc/sys/kernel/random/boot_id").strip()
    assert ssh.ask("echo here") == "here\n"
    multi.power_cut()

    with pytest.raises(NoResult, match="started again during the test"):
        ssh.ask("echo x >/tmp/written")
    with pytest.raises(NoResult, match="started again during the test"):
        ssh.put("/tmp/written", b"x")
    assert not (multi.root / "tmp/written").exists()


# Small parts


def test_the_note_is_there_before_the_start(multi):
    """Otherwise nobody would know who has to bring it back."""
    script = multiboot.PREPARE
    assert script.index("mv -f @NOTE@.new") < script.index("mv -f /boot/STARTUP_ONCE.new")
    assert script.index("sync") < script.index("mv -f @NOTE@.new")


def test_nothing_writes_startup():
    """Only names that go on after STARTUP may be the target of a command that writes."""
    for script in (multiboot.PREPARE, multiboot.RESTART, multiboot.LOOK, multiboot.INSPECT):
        for line in script.splitlines():
            if line.split()[:1] and line.split()[0] in ("cp", "mv", "rm"):
                assert line.split()[-1].startswith(("/boot/STARTUP_ONCE", "@NOTE@"))


def test_known_hosts(tmp_path):
    path = tmp_path / "known_hosts"
    path.write_text("# x\n192.0.2.10,other ssh-rsa AAAA1 me\n[192.0.2.10]:2222 ssh-rsa AAAA2\n")
    assert multiboot.known_keys(path, "192.0.2.10") == {("ssh-rsa", "AAAA1")}
    assert multiboot.known_keys(path, "192.0.2.10", 2222) == {("ssh-rsa", "AAAA2")}


def test_known_hosts_with_hidden_names(tmp_path):
    key, path = tmp_path / "key", tmp_path / "known_hosts"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key], check=True)
    kind, value = key.with_name("key.pub").read_text().split()[:2]
    path.write_text(f"192.0.2.10 {kind} {value}\n")
    subprocess.run(["ssh-keygen", "-H", "-f", path], check=True, capture_output=True)
    assert "192.0.2.10" not in path.read_text()

    assert multiboot.known_keys(path, "192.0.2.10") == {(kind, value)}
    assert multiboot.known_keys(path, "192.0.2.11") == set()
    key.with_name("key.pub").unlink()
    assert multiboot.public_key(key) == value


def test_it_is_registered():
    (entry,) = entry_points(group="dvb_testfarm.places", name="multiboot-receiver")
    assert entry.load() is multiboot.MultibootReceiver
