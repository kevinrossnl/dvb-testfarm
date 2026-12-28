# SPDX-License-Identifier: GPL-2.0-or-later
"""More than the content of files comes back, and what happens when that fails."""

import contextlib
import os
import signal
import subprocess
import time
from threading import Thread

import pytest

from dvb_testfarm import state
from dvb_testfarm.lock import Lock
from dvb_testfarm.outcome import NoResult, Reason
from dvb_testfarm.systems.enigma2 import Enigma2
from dvb_testfarm.undo import ROOT, CannotKeep, Undo, by_itself

from .conftest import next_second
from .test_undo import SAFE, files, menu, round  # noqa: F401 - fixtures

VAULT = ROOT.lstrip("/")


@pytest.fixture
def folder(receiver):
    return receiver.root / "etc/enigma2"


def test_rights_come_back(receiver, folder, round):  # noqa: F811
    (folder / "lamedb").chmod(0o640)
    (folder / "example").chmod(0o750)
    one = round()
    (folder / "lamedb").chmod(0o777)
    (folder / "example").chmod(0o700)
    (folder / "example/account.token").chmod(0o666)
    (folder / "bouquets.tv").write_text("other")
    (folder / "bouquets.tv").chmod(0o600)
    one.finish()

    modes = {
        name: (folder / name).stat().st_mode & 0o777
        for name in ("lamedb", "example", "example/account.token", "bouquets.tv")
    }
    assert modes["lamedb"] == 0o640 and modes["example"] == 0o750
    assert modes["example/account.token"] == modes["bouquets.tv"] != 0o600


@pytest.mark.skipif(os.getuid() != 0, reason="only root can change the owner of a file")
def test_the_owner_comes_back(folder, round):  # noqa: F811
    os.chown(folder / "lamedb", 12, 34)
    one = round()
    os.chown(folder / "lamedb", 0, 0)
    one.finish()

    about = (folder / "lamedb").stat()
    assert (about.st_uid, about.st_gid) == (12, 34)


def test_empty_folders_come_back(folder, round):  # noqa: F811
    (folder / "empty/deeper").mkdir(parents=True)
    (folder / "empty").chmod(0o750)
    one = round()
    (folder / "empty/deeper").rmdir()
    (folder / "empty").rmdir()
    one.finish()

    assert (folder / "empty/deeper").is_dir()
    assert (folder / "empty").stat().st_mode & 0o777 == 0o750


def test_a_link_with_the_same_content(folder, round):  # noqa: F811
    (folder / "other").write_text((folder / "lamedb").read_text())
    (folder / "link").symlink_to("lamedb")
    one = round()
    (folder / "lamedb").unlink()
    (folder / "lamedb").symlink_to("other")
    (folder / "link").unlink()
    (folder / "link").symlink_to("other")
    one.finish()

    assert not (folder / "lamedb").is_symlink()
    assert os.readlink(folder / "link") == "lamedb"


def test_a_folder_in_the_place_of_a_file(receiver, folder, round):  # noqa: F811
    before = files(receiver)
    one = round()
    (folder / "lamedb").unlink()
    (folder / "lamedb/inside").mkdir(parents=True)
    (folder / "lamedb/inside/file").write_text("x")
    (folder / "bouquets.tv").unlink()
    (folder / "bouquets.tv").symlink_to("example")
    one.finish()

    assert files(receiver) == before


def test_a_disk_that_is_full_while_putting_back(receiver, folder, round, place, visit):  # noqa: F811
    before = files(receiver)
    one = round()
    (folder / "lamedb").write_text("other")
    (folder / "bouquets.tv").write_text("other")
    receiver.program("cp", 'case $* in *lamedb*) : >"$3"; exit 1 ;; esac\nexec /bin/cp "$@"')

    with pytest.raises(NoResult, match="not put back: /etc/enigma2/lamedb") as caught:
        one.finish()
    assert caught.value.reason is Reason.NOT_RESTORED
    assert not list(folder.glob("*.dvb-testfarm"))
    assert (folder / "lamedb").read_text() == "other"  # not half of the original
    assert (folder / "bouquets.tv").read_text() == before["etc/enigma2/bouquets.tv"].decode()
    # enigma2 runs again, with what there is.
    assert any(path.read_text() == "enigma2\n" for path in receiver.root.glob("proc/*/comm"))

    (receiver.home / "bin/cp").unlink()
    two = visit(place(), SAFE)
    two.start()
    two.finish()
    assert files(receiver) == before


def test_what_was_put_back_is_not_put_back_again(receiver, folder, round, place, visit):  # noqa: F811
    """The answer got lost. Then the user changes something, and that has to stay."""
    one = round()
    dut = one.place
    dut.write("/etc/enigma2/lamedb", b"other")
    dut.ssh.call(f"sh {dut._undo.folder}/restore.sh", timeout=60)
    receiver.fault("down")
    with pytest.raises(NoResult):
        one.finish()
    receiver.repair("down")
    (folder / "lamedb").write_text("the list of the user")

    two = visit(place(), SAFE)
    two.start()
    two.finish()

    assert (folder / "lamedb").read_text() == "the list of the user"
    assert not (receiver.root / VAULT).exists()


def test_a_round_that_lost_its_lock_stops_nothing(receiver, folder, round, ssh):  # noqa: F811
    one = round()
    (folder / "lamedb").write_text("other")
    (receiver.root / "media/hdd/dvb-testfarm.lock").unlink()
    Lock(ssh, "bob", "/media/hdd", 600).acquire(0)
    calls = len(receiver.calls)

    with pytest.raises(NoResult, match="now held by bob"):
        one.finish()

    assert len(receiver.calls) > calls
    assert (folder / "lamedb").read_text() == "other"
    assert (receiver.root / VAULT).exists()  # for the next round


def test_a_round_that_somebody_else_put_back(receiver, folder, round, ssh):  # noqa: F811
    """This computer slept and lost the lock. Its test must not change anything any more."""
    one = round()
    before = (folder / "lamedb").read_text()
    Undo(ssh, one.place._round.id, Enigma2()).restore()

    with pytest.raises(RuntimeError, match="put back already"):
        one.place.write("/etc/enigma2/lamedb", b"other")
    with pytest.raises(RuntimeError, match="put back already"):
        one.place.cover("/etc/resolv.conf")
    assert (folder / "lamedb").read_text() == before
    assert not (receiver.root / VAULT).exists()
    one.finish()


# Outside the settings and channel lists


@pytest.fixture
def later(receiver):
    """What the image has is older than the test: the times of files have whole seconds."""
    return next_second


def test_a_replaced_file_keeps_everything(receiver, round):  # noqa: F811
    """Its content, rights and time; and a link stays that link, also one to nowhere."""
    folder = receiver.root / "usr/share/enigma2"
    program = receiver.file("usr/share/enigma2/program", "original")
    program.chmod(0o754)
    os.utime(program, (1_600_000_000, 1_600_000_000))
    (folder / "tool").symlink_to("program")
    (folder / "nowhere").symlink_to("../none")
    one = round()
    dut = one.place
    dut.stop_enigma2()
    names = ("program", "tool", "nowhere")
    dut._undo.install({f"/usr/share/enigma2/{name}": (b"new", 0o700) for name in names})
    assert (folder / "tool").read_text() == "new"
    one.finish()

    about = program.stat()
    assert program.read_text() == "original"
    assert about.st_mode & 0o777 == 0o754 and about.st_mtime == 1_600_000_000
    assert os.readlink(folder / "tool") == "program"
    assert os.readlink(folder / "nowhere") == "../none"


def test_a_file_with_two_names(receiver, round):  # noqa: F811
    first = receiver.file("usr/share/enigma2/first", "both")
    (first.parent / "second").hardlink_to(first)
    one = round()

    with pytest.raises(CannotKeep, match="has another name too"):
        one.place.write("/usr/share/enigma2/first", b"x")
    one.place.stop_enigma2()
    one.place._undo.install({"/usr/share/enigma2/first": (b"new", 0o644)})
    one.finish()

    assert first.read_text() == (first.parent / "second").read_text() == "both"


@pytest.mark.parametrize("path", ["/usr/lib/enigma2/tool", "/etc/enigma2/tool"])
@pytest.mark.parametrize("change", ["rm {0}", "ln -sf abcd {0}"])
def test_a_link_that_is_lost_or_goes_elsewhere(receiver, ssh, path, change):
    """/sbin/iwlist disappeared like this, and the comparison did not say so."""
    (receiver.root / path[1:]).symlink_to("efgh")  # as long as the other
    before = state.record(ssh, Enigma2(), installed=True)
    ssh.ask(change.format(path))
    after = state.record(ssh, Enigma2(), before["salt"], True)

    (found,) = [name for name in state.differences(before, after) if name.startswith("link:")]
    assert found.startswith(f"link:{path} (")


def test_other_changes_are_told(receiver, round, later):  # noqa: F811
    receiver.file("usr/share/enigma2/gone/a", "x")
    receiver.file("etc/hosts", "x").chmod(0o644)
    receiver.file("etc/kept", "x")
    receiver.file("etc/passwd.old", "x")
    one = round()
    later()
    one.place.keep("/etc/kept")
    one.place.write("/etc/hostname", b"other")
    script = (
        "echo x >/usr/share/enigma2/new; rm /usr/share/enigma2/gone/a; chmod 600 /etc/hosts;"
        " echo y >/etc/kept; echo z >/var/log/new; echo z >/etc/enigma2/new;"
        " echo y >/etc/passwd.old; touch -d 2020-01-01 /etc/passwd.old"
    )
    one.place.run(["sh", "-c", script])
    one.finish()

    (told,) = [text for text in one.remarks if text.startswith("changed outside")]
    names = sorted(told.partition(": ")[2].split(", ")[:3])
    assert names == ["/etc/hosts", "/etc/passwd.old", "/usr/share/enigma2/new"]
    assert "/usr/share/enigma2/gone (a name was removed there" in told
    for quiet in ("kept", "hostname", "/var/log", "/etc/enigma2", "/etc ("):
        assert quiet not in told


def test_nothing_is_told_without_changes(round, later):  # noqa: F811
    one = round()
    later()
    one.place.write("/etc/enigma2/lamedb", b"other")
    one.place.write("/etc/hostname", b"other")
    one.place.restart()
    one.finish()

    assert one.remarks == []


@pytest.mark.parametrize("missing", ["-c", "-prune"])
def test_a_receiver_that_cannot_tell(receiver, round, missing):  # noqa: F811
    program = {"-c": "stat", "-prune": "find"}[missing]
    receiver.program(
        program, f'case "$*" in *{missing}*) exit 1 ;; esac; exec /usr/bin/{program} "$@"'
    )
    one = round()
    one.finish()

    assert any("cannot tell which other files changed" in text for text in one.remarks)


def test_the_same_again_is_no_change(receiver, round, later):  # noqa: F811
    """At every start of enigma2 openATV writes the time zone again, as it was."""
    receiver.file("usr/share/zoneinfo/here", "x")
    receiver.file("etc/timezone", "Europe/Berlin\n")
    receiver.file("etc/hosts", "x")
    zone = receiver.root / "etc/localtime"
    zone.symlink_to("/usr/share/zoneinfo/here")
    one = round()
    later()
    for path, text in (("timezone", "Europe/Berlin\n"), ("hosts", "y")):
        (receiver.root / "etc" / path).unlink()
        receiver.file(f"etc/{path}", text)
    zone.unlink()
    zone.symlink_to("/usr/share/zoneinfo/here")
    one.finish()

    assert one.remarks == [
        "changed outside what is put back, by the test or by the receiver itself: /etc/hosts"
    ]


def test_a_link_to_another_place_and_a_file_that_is_gone(receiver, round, later):  # noqa: F811
    zone = receiver.root / "etc/localtime"
    zone.symlink_to("/usr/share/zoneinfo/here")
    receiver.file("etc/hosts", "x")
    receiver.file("etc/timezone", "x")
    one = round()
    later()
    zone.unlink()
    zone.symlink_to("/usr/share/zoneinfo/else")
    receiver.file("etc/timezone", "x")
    (receiver.root / "etc/hosts").unlink()
    one.finish()

    (told,) = one.remarks
    assert told.endswith("itself: /etc/localtime, /etc/hosts (gone)")


def test_what_a_receiver_does_by_itself(receiver, round, later):  # noqa: F811
    own = ("home/root/logs/plugin.log", "var/local/profile", "var/lib/samba/gencache.tdb")
    for path in (*own, "var/lib/samba/registry.tdb"):
        receiver.file(path, "old")
    one = round()
    later()
    for path in (*own, "var/lib/samba/registry.tdb", "var/lib/samba/msg.lock/1419"):
        receiver.file(path, "new")
    one.finish()

    (told,) = [text for text in one.remarks if text.startswith("changed outside")]
    assert told.endswith("itself: /var/lib/samba/registry.tdb")


@pytest.mark.parametrize(
    "path, answer",
    [
        ("/var/log", True),
        ("/var/log/a/b", True),
        ("/var/logs", False),
        ("/var/lib/samba/smbXsrv_open_global.tdb", True),
        ("/var/lib/samba/private/names.tdb", False),
        ("/var/lib/samba/private/secrets.tdb", False),
        ("/var/lib/samba/registry.tdb", False),
        ("/var/lib/samba/namesxtdb", False),
    ],
)
def test_the_names_of_what_it_does_by_itself(path, answer):
    assert by_itself(path) is answer


# The storage of the image, mounted twice


@pytest.fixture(params=["pretended", "real"])
def twice(request, receiver):
    """As on the Vu+ Solo 4K: /boot is the storage that / is on, from its top."""
    root, boot = receiver.root, receiver.root / "boot"
    receiver.add("proc/mounts", "/dev/root /boot ext4 rw,relatime 0 0\n")
    if request.param == "real":
        if os.getuid() != 0:
            pytest.skip("only root can mount")
        for path in boot.iterdir():
            path.rename(root / path.name)
        if subprocess.run(["mount", "--bind", root, boot], capture_output=True).returncode:
            pytest.skip("this computer does not allow mounting")
        yield receiver
        subprocess.run(["umount", boot], check=True)
        return
    for name in ("etc/hosts", "usr/share/enigma2/x", "var/lib/dvb-testfarm/x", "etc/enigma2/x"):
        receiver.file(f"boot/{name}", "x")
    receiver.program(
        "stat",
        'case "$1 $2 $3" in "-c %d:%i ."|"-c %d:%i ./boot") echo 9:2 ;;'
        ' *) exec /usr/bin/stat "$@" ;; esac',
    )
    yield receiver


def test_nothing_is_told_twice(twice, round, later):  # noqa: F811
    twice.file("etc/hosts", "x")
    one = round()
    later()
    twice.file("etc/hosts", "y")
    twice.file("etc/enigma2/new", "y")
    for path in ("etc/hosts", "etc/enigma2/x", "var/lib/dvb-testfarm/x"):
        if (twice.root / "boot" / path).exists():
            twice.file(f"boot/{path}", "y")  # what the second mount shows of the same
    one.finish()

    assert one.remarks == [
        "changed outside what is put back, by the test or by the receiver itself: /etc/hosts"
    ]


@pytest.mark.parametrize("name", ["STARTUP", "STARTUP_ONCE"])
def test_what_chooses_an_image_is_still_compared(twice, round, name):  # noqa: F811
    one = round()
    one.place.run(["sh", "-c", f"echo other >/boot/{name}"])

    with pytest.raises(NoResult, match=f"file:/boot/{name} .(changed|new).") as caught:
        one.finish()
    assert caught.value.reason is Reason.NOT_RESTORED


@pytest.mark.parametrize("path", ["/STARTUP", "/STARTUP_ONCE", "/zImage", "/linuxrootfs2/etc/x"])
def test_the_other_names_of_what_starts_are_refused_too(ssh, path):
    undo = Undo(ssh, "abc", Enigma2())
    undo.begin()
    with pytest.raises(CannotKeep, match="never changes this"):
        undo.keep(path)
    undo.restore()


def test_an_image_in_a_folder_of_the_storage(receiver, round, later):  # noqa: F811
    """Then /boot shows all images, and only the one that runs is there twice."""
    receiver.add("proc/mounts", "/dev/root /boot ext4 rw,relatime 0 0\n")
    for slot in "01":
        receiver.file(f"boot/linuxrootfs{slot}/etc/hosts", "x")
    receiver.program(
        "stat",
        'case "$1 $2 $3" in "-c %d:%i ."|"-c %d:%i ./boot/linuxrootfs0") echo 9:7 ;;'
        ' "-c %d:%i ./boot") echo 9:2 ;; *) exec /usr/bin/stat "$@" ;; esac',
    )
    one = round()
    later()
    for slot in "01":
        receiver.file(f"boot/linuxrootfs{slot}/etc/hosts", "y")
    one.finish()

    (told,) = one.remarks
    assert told.endswith("itself: /boot/linuxrootfs1/etc/hosts")


# Storage of another device


@pytest.fixture
def server(receiver):
    folder = receiver.root / "media/net/films"
    receiver.add("proc/mounts", f"server:/films {folder} nfs rw 0 0\n")
    return folder


def test_no_writing_on_network_storage(receiver, server, round):  # noqa: F811
    (receiver.root / "etc/films").symlink_to(server)
    one = round()
    for path in ("/media/net/films/new", "/etc/films/new"):
        for change in (one.place.keep, lambda path: one.place.write(path, b"x")):
            with pytest.raises(CannotKeep, match="is on network storage"):
                change(path)
    one.finish()

    assert list(server.iterdir()) == []


@pytest.mark.parametrize("how", ["setting", "link"])
def test_a_recording_on_network_storage_is_told(receiver, server, round, later, how):  # noqa: F811
    (server / "old.ts").write_text("x")
    os.utime(server / "old.ts", (1_600_000_000, 1_600_000_000))
    if how == "setting":
        receiver.add("etc/enigma2/settings", f"config.usage.default_path={server}/\n")
    else:
        (receiver.root / "media/hdd/movie").rmdir()
        (receiver.root / "media/hdd/movie").symlink_to(server)
    one = round()
    later()
    (server / "20260101 1200 - Example.ts").write_text("x")
    one.finish()

    (told,) = [text for text in one.remarks if "network storage" in text]
    assert "20260101 1200 - Example.ts" in told and "old.ts" not in told


def test_a_server_that_is_gone_does_not_stop_the_round(receiver, server, round):  # noqa: F811
    receiver.program("readlink", 'case $* in *movie*) sleep 60 ;; esac; exec /bin/readlink "$@"')
    one = round()
    begin = time.monotonic()
    one.finish()

    assert time.monotonic() - begin < 40


# Putting back that stops halfway


@pytest.mark.parametrize(
    ("program", "at"),
    # The first of each belongs to the lock.
    [("mv", at) for at in range(2, 7)]
    + [("rm", at) for at in range(2, 5)]
    + [("chmod", 1), ("cp", 1)],
)
def test_putting_back_that_is_killed(receiver, folder, round, place, visit, program, at):  # noqa: F811
    """As when the power fails. The next round goes on from any point."""
    (folder / "sub").mkdir()
    (folder / "sub/link").symlink_to("../lamedb")
    receiver.file("usr/share/enigma2/original", "x")
    receiver.file("etc/hosts", "x")
    before = files(receiver)
    one = round()
    dut = one.place
    dut.write("/etc/hostname", b"other")
    dut.write("/etc/hosts", b"other")
    dut.write("/etc/none", b"other")
    dut.write("/etc/enigma2/lamedb", b"other")
    (folder / "bouquets.tv").unlink()
    (folder / "sub/link").unlink()
    (folder / "new").write_text("x")
    (folder / "timers.xml").chmod(0o600)

    count, there = receiver.home / "count", receiver.home / "there"
    # It waits inside this shell, and nobody ever writes. A program that waits could start
    # just after the look at what runs here, and then nothing stops it.
    os.mkfifo(receiver.home / "never")
    receiver.program(
        program,
        f'echo >>"{count}"\n'
        f'[ "$(wc -l <"{count}")" -ne {at} ] ||'
        f' {{ : >"{there}"; read -r nothing <"{receiver.home / "never"}"; }}\n'
        f'exec /bin/{program} "$@"',
    )
    count.unlink(missing_ok=True)

    def kill():
        while not there.exists():
            time.sleep(0.01)
        for process in receiver.processes():
            with contextlib.suppress(ProcessLookupError):
                os.kill(process, signal.SIGKILL)

    killer = Thread(target=kill, daemon=True)
    killer.start()
    with contextlib.suppress(NoResult):
        one.finish()
    killer.join(5)
    assert there.exists()
    (receiver.home / f"bin/{program}").unlink()

    two = visit(place(), SAFE)
    two.start()
    two.finish()

    assert files(receiver) == before
    assert os.readlink(folder / "sub/link") == "../lamedb"
    assert (folder / "timers.xml").stat().st_mode & 0o777 != 0o600
    assert not (receiver.root / VAULT).exists()


def test_a_part_that_did_not_run_is_noticed(receiver, folder, round, place, visit):  # noqa: F811
    """What is new, and rights, have no sum that shows it."""
    one = round()
    (folder / "new").write_text("x")
    (folder / "lamedb").chmod(0o600)
    for program in ("rm", "chmod"):
        receiver.program(program, f'case $* in */etc/*) ;; *) exec /bin/{program} "$@" ;; esac')
    with pytest.raises(NoResult) as caught:
        one.finish()
    assert "not put back: /etc/enigma2/lamedb; /etc/enigma2/new" in str(caught.value)
    assert (receiver.root / VAULT).exists()


def test_copies_that_are_not_complete_are_never_used(receiver, folder, ssh):
    """The script can also be run by hand. What has no copy would look new, and go away."""
    undo = Undo(ssh, "abc", Enigma2())
    undo.begin()
    vault = receiver.root / undo.folder.lstrip("/")
    (vault / "ready").unlink()
    (copy,) = vault.rglob("lamedb")
    copy.unlink()
    ssh.ask(f"sh {undo.folder}/restore.sh")

    assert (folder / "lamedb").exists()
