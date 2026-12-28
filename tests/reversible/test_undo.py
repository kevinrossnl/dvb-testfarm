# SPDX-License-Identifier: GPL-2.0-or-later
"""What a test changes on a receiver comes back, also when things go wrong."""

import shutil
import signal
import subprocess
import time
from threading import Thread

import pytest

from dvb_testfarm import health
from dvb_testfarm.connect import openwebif
from dvb_testfarm.needs import Impact, Needs
from dvb_testfarm.outcome import NoResult, Reason
from dvb_testfarm.places import receiver as module
from dvb_testfarm.screens.files import Files
from dvb_testfarm.systems.enigma2 import Enigma2
from dvb_testfarm.undo import ROOT, CannotKeep, Undo, left_behind

VAULT = ROOT.lstrip("/")
CHANGES = Needs(impact=Impact.REVERSIBLE)
SAFE = Needs(impact=Impact.SAFE)
OWN = ("proc/", "etc/enigma2/settings", "media/hdd/dvb-testfarm.lock")


@pytest.fixture(autouse=True)
def menu(receiver):
    receiver.file("usr/share/enigma2/menu.xml", "<menu/>")


def files(receiver):
    """Every file, without what enigma2 changes by itself."""
    return {name: data for name, data in receiver.everything().items() if not name.startswith(OWN)}


def settings(receiver):
    lines = (receiver.root / "etc/enigma2/settings").read_text().splitlines()
    return sorted(line for line in lines if "startCounter" not in line)


@pytest.fixture
def round(place, visit):
    """A round that has started, with its place."""

    def make(needs=CHANGES, **settings):
        one = visit(place(**settings), needs)
        one.start()
        return one

    return make


def test_everything_comes_back(receiver, round):
    before, lines = files(receiver), settings(receiver)
    mode = (receiver.root / "etc/hostname").stat().st_mode
    one = round()
    dut = one.place

    dut.write("/etc/enigma2/lamedb", b"other")
    dut.write("/etc/enigma2/a new file.tv", b"x")
    dut.write("/etc/hostname", b"another\n")
    dut.write("/tmp/new", b"x")
    dut.run(["mkdir", "-p", "/tmp/dvb-testfarm-late-1/2"])
    dut.run(["sh", "-c", "rm /etc/enigma2/bouquets.tv; mkdir /etc/enigma2/new"])
    dut.run(["sh", "-c", "echo config.new=1 >>/etc/enigma2/settings"])
    dut.keep("/usr/share/kept")
    dut.run(["sh", "-c", "mkdir -p /usr/share && echo 1 >/usr/share/kept"])
    assert dut.read("/etc/hostname") == b"another\n"
    one.finish()

    assert files(receiver) == before
    assert settings(receiver) == lines
    assert not (receiver.root / "etc/enigma2/new").exists()
    assert list((receiver.root / "tmp").iterdir()) == []
    assert not (receiver.root / VAULT).exists()
    assert (receiver.root / "etc/hostname").stat().st_mode == mode
    assert one.remarks == []  # that we started enigma2 again is no news


def test_a_new_crash_log_does_not_stay(receiver, round):
    """enigma2 tells about it at its next start, and then the keys of a test do nothing."""
    old = receiver.file("home/root/logs/20250101-enigma2-crash.log", "old\n")
    one = round()
    new = [
        receiver.file(f"{folder}/20260101 enigma2-crash.log", "KeyError: 'x'\n")
        for folder in ("home/root/logs", "media/hdd")
    ]
    one.finish()

    assert old.exists() and not any(path.exists() for path in new)
    assert "new crash report: 20260101 enigma2-crash.log" in one.remarks


@pytest.mark.parametrize("through_a_link", [False, True])
def test_a_crash_log_on_shared_storage_stays(receiver, round, through_a_link):
    """Another receiver writes there too, so the new one may not be ours."""
    root = receiver.root
    if through_a_link:
        shared = root / "media/net/films"
        (root / "media/hdd/logs").symlink_to(shared)
    else:
        shared = root / "media/hdd/logs"
        shared.mkdir()
    receiver.add("proc/mounts", f"//server/x {shared} cifs rw 0 0\n")
    one = round()
    shared = receiver.file("media/hdd/logs/20260101 enigma2-crash.log", "KeyError: 'x'\n")
    own = receiver.file("home/root/logs/20260101 enigma2-crash.log", "KeyError: 'x'\n")
    one.finish()

    assert shared.exists() and not own.exists()


def test_a_token_is_not_copied(receiver, round):
    one = round()

    copies = [path.name for path in (receiver.root / VAULT).rglob("*") if path.is_file()]
    assert "lamedb" in copies and "account.token" not in copies
    assert (receiver.root / VAULT).stat().st_mode & 0o077 == 0
    with pytest.raises(CannotKeep, match="holds a secret"):
        one.place.write("/etc/enigma2/example/account.token", b"other")
    one.finish()

    assert (receiver.root / "etc/enigma2/example/account.token").read_text() == "hunter2token"


@pytest.mark.parametrize("path", ["/boot/STARTUP", "/boot/new", "/proc/uptime", "/tmp/link"])
def test_what_a_test_never_changes(receiver, round, path):
    (receiver.root / "tmp/link").symlink_to(receiver.root / "boot/STARTUP")
    before = files(receiver)
    one = round()

    with pytest.raises(CannotKeep, match="never changes this"):
        one.place.write(path, b"x")
    one.finish()

    assert files(receiver) == before


def test_a_file_in_a_folder_that_is_not_there(round):
    one = round()
    with pytest.raises(FileNotFoundError):
        one.place.write("/etc/none/file", b"x")
    one.finish()


def test_folders_that_are_not_there(receiver, round):
    before = files(receiver)
    one = round()
    assert one.place.keep("/usr/share/a/b/c/file") is None
    one.place.run(["sh", "-c", "mkdir -p /usr/share/a/b/c; echo 1 >/usr/share/a/b/c/file"])
    one.finish()

    assert files(receiver) == before
    assert not (receiver.root / "usr/share/a").exists()


@pytest.mark.parametrize("path", ["file", "/etc/", "/etc/../boot/x", "/a\nb", ""])
def test_not_the_path_of_a_file(round, path):
    one = round()
    for action in (one.place.keep, one.place.cover, lambda path: one.place.write(path, b"")):
        with pytest.raises(ValueError, match="not the full path"):
            action(path)
    one.finish()


def test_a_link_stays_a_link(receiver, round):
    link, target = receiver.root / "etc/link", receiver.root / "etc/hostname"
    link.symlink_to(target)
    one = round()
    one.place.write("/etc/link", b"other")
    assert target.read_text() == "other"
    one.finish()

    assert link.is_symlink() and target.read_text() == "hiddentv\n"


@pytest.mark.parametrize("cut", [False, True])
def test_together_with_the_files_of_a_test(receiver, round, cut):
    """The fixture `files` moves the original away, and puts it back before we do."""
    before = files(receiver)
    one = round()
    prepared = Files(one.place)
    prepared.put("/usr/share/enigma2/menu.xml", b"other")
    prepared.put("/usr/share/enigma2/new.xml", b"new")
    prepared.put("/etc/enigma2/lamedb", b"other")
    if not cut:
        prepared.put_back()
    one.finish()

    assert files(receiver) == before


@pytest.mark.parametrize("cut", [False, True])
def test_a_link_together_with_the_files_of_a_test(receiver, round, cut):
    """Such as /sbin/iwlist, a link to iwconfig: in another folder it points to nothing."""
    receiver.file("sbin/iwconfig", "the program")
    link = receiver.root / "sbin/iwlist"
    link.symlink_to("iwconfig")
    one = round()
    prepared = Files(one.place)
    prepared.put("/sbin/iwlist", b"other")
    if not cut:
        prepared.put_back()
    one.finish()

    assert link.is_symlink() and link.readlink().name == "iwconfig"
    assert not (receiver.root / "sbin/.dvb-testfarm-kept").exists()
    assert (receiver.root / "sbin/iwconfig").read_text() == "the program"


def test_a_program_that_disappeared_is_named(receiver, round):
    program = receiver.file("sbin/iwconfig", "the program")
    one = round()
    program.unlink()
    with pytest.raises(NoResult, match="installed:/sbin/iwconfig \\(gone\\)"):
        one.finish()


def test_a_safe_test_cannot_write(receiver, round):
    one = round(SAFE)
    for action in (
        lambda: one.place.write("/tmp/x", b""),
        lambda: one.place.cover("/etc/resolv.conf"),
        one.place.restart,
        lambda: one.place.install("/tmp"),
    ):
        with pytest.raises(PermissionError, match='impact="reversible"'):
            action()
    one.finish()
    assert not (receiver.home / "starts.jsonl").exists()


def test_a_safe_test_that_changes_a_program_is_noticed(receiver, round):
    """`safe` is a promise; dut.run is not checked. The before/after still shows a change."""
    receiver.file("usr/bin/tool", "the program")
    one = round(SAFE)

    one.place.run(["sh", "-c", "echo changed >/usr/bin/tool"])

    with pytest.raises(NoResult, match="differs from before the test.*/usr/bin/tool"):
        one.finish()


def script(text):
    return lambda dut: dut.run(["sh", "-c", text])


@pytest.mark.parametrize(
    ("change", "name"),
    [
        (script("echo new >/home/root/new"), "/home/root/new (new)"),
        (script("echo other >>/home/root/notes"), "/home/root/notes (changed)"),
        (script("rm /home/root/notes"), "/home/root/notes (gone)"),
        (script("chmod 600 /home/root/notes"), "/home/root/notes (changed)"),
        (script("mkdir /home/root/folder"), "/home/root/folder (new)"),
        (script("chmod 700 /home/root/empty"), "/home/root/empty (changed)"),
        (script("rmdir /home/root/empty"), "/home/root/empty (gone)"),
        (
            script("rm /home/root/link; ln -s elsewhere /home/root/link"),
            "/home/root/link (changed)",
        ),
        (script("echo x >'/home/root/two words'"), "/home/root/two words (new)"),
        (script("echo x >/etc/hostname"), "/etc/hostname (changed)"),
        (script("echo x >/etc/tuxbox/notes.txt"), "/etc/tuxbox/notes.txt (new)"),
        (script("chmod 600 /etc/enigma2/lamedb"), "/etc/enigma2/lamedb (changed)"),
        (script("echo x >/etc/enigma2/example/account.token"), "account.token (changed)"),
        # With the size and the time that it had. The system counts in whole seconds here.
        (
            script(
                "sleep 1; touch -r /home/root/notes /tmp/t; echo mine >/home/root/notes;"
                " touch -r /tmp/t /home/root/notes"
            ),
            "/home/root/notes (changed)",
        ),
    ],
)
def test_a_safe_test_that_changes_something_elsewhere_is_told(receiver, round, change, name):
    """Nothing of this is put back, so somebody has to know."""
    home = receiver.root / "home/root"
    receiver.file("home/root/notes", "text\n")
    (home / "empty").mkdir()
    (home / "link").symlink_to("notes")
    one = round(SAFE)

    assert change(one.place).code == 0
    one.finish()

    (remark,) = one.remarks
    assert remark.startswith("changed during a safe test, and not put back: ")
    assert remark.endswith(name)


def test_what_the_receiver_changes_by_itself_is_no_news_in_a_safe_test(receiver, round):
    receiver.file("home/root/cache", "1")
    one = round(SAFE, expected_changes=["file:/home/root/cache because the plugin does that"])
    receiver.file("home/root/cache", "2")
    receiver.file("var/log/other", "x\n")
    receiver.file("var/run/some.pid", "1\n")
    receiver.file("tmp/x", "x\n")
    receiver.file("etc/enigma2/epg.dat", "x")
    receiver.file("etc/enigma2/lamedb", receiver.root.joinpath("etc/enigma2/lamedb").read_text())
    one.finish()

    assert one.remarks == []


def test_a_receiver_that_cannot_tell_what_a_safe_test_changed(receiver, round):
    receiver.program("stat", "exit 1")
    receiver.program("ls", 'case "$*" in *-ldnc*) exit 1 ;; esac\nPATH=${PATH#*:} exec ls "$@"')
    one = round(SAFE)
    one.finish()

    assert any("cannot tell which other files changed" in remark for remark in one.remarks)


@pytest.fixture
def no_stat(receiver):
    """Such as an image with busybox 1.24: then `ls` has to tell."""
    receiver.program("stat", "exit 127")


@pytest.fixture
def old_xargs(receiver):
    """That of OpenPLi 10 does not know `-0`."""
    receiver.program(
        "xargs",
        'case $1 in -0) echo "xargs: invalid option -- 0" >&2; exit 1 ;; esac\n'
        'PATH=${PATH#*:} exec xargs "$@"',
    )


@pytest.mark.parametrize("missing", ["no_stat", "old_xargs"])
def test_what_a_safe_test_changed_on_an_image_that_misses_something(
    receiver, round, request, missing
):
    request.getfixturevalue(missing)
    home = receiver.root / "home/root"
    for name in ("two words", "gone", "other rights"):
        receiver.file(f"home/root/{name}", "text\n")
    (home / "link").symlink_to("notes")
    (home / "folder").mkdir()
    one = round(SAFE)
    script(
        "cd /home/root; echo more >>'two words'; rm gone; chmod 600 'other rights'; echo 1 >new;"
        " rm link; ln -s elsewhere link; chmod 700 folder"
    )(one.place)
    one.finish()

    (remark,) = one.remarks
    names = {"two words": "changed", "gone": "gone", "other rights": "changed", "new": "new"}
    names |= {"link": "changed", "folder": "changed"}
    found = set(remark.partition("put back: ")[2].split(", "))
    assert found == {f"/home/root/{name} ({what})" for name, what in names.items()}


def test_nothing_changed_without_stat(receiver, round, no_stat):
    one = round(SAFE)
    one.finish()
    assert one.remarks == []


def test_a_program_that_changed_without_a_full_xargs(receiver, round, old_xargs):
    receiver.file("usr/bin/tool", "the program")
    one = round(SAFE)
    one.place.run(["sh", "-c", "echo changed >/usr/bin/tool"])
    with pytest.raises(NoResult, match="installed:/usr/bin/tool"):
        one.finish()


def test_rights_come_back_without_a_full_xargs(receiver, round, old_xargs):
    path = receiver.root / "etc/enigma2/lamedb"
    path.chmod(0o640)
    one = round()
    one.place.run(["chmod", "777", "/etc/enigma2/lamedb"])
    one.finish()
    assert path.stat().st_mode & 0o777 == 0o640


def test_what_else_changed_is_told_without_a_full_xargs(receiver, round, old_xargs):
    one = round()
    time.sleep(1.1)  # the receiver counts in whole seconds
    receiver.file("home/root/new", "x")
    one.finish()
    assert any("/home/root/new" in remark for remark in one.remarks)


def test_many_changes_in_a_safe_test_stay_readable(receiver, round):
    one = round(SAFE)
    for number in range(30):
        receiver.file(f"home/root/{number}", "x")
    one.finish()

    assert one.remarks[0].endswith("and 20 more")


class Web(openwebif.OpenWebif):
    """Remembers what it would send."""

    def __init__(self, dut, **more):
        super().__init__(dut, **more)
        self.sent = []

    def _send(self, method, path, arguments, timeout):
        self.sent.append(path)


CHANGING = [
    ("get", "/api/powerstate", {"newstate": "5"}),
    ("get", "/api/powerstate?newstate=5", {}),
    ("get", "/web/powerstate", {"newstate": "5"}),
    ("get", "/api/zap", {"sRef": "1:0:1:1:1:1:1:0:0:0:"}),
    ("get", "/api/saveconfig", {"key": "config.x", "value": "1"}),
    ("get", "/api/vol", {"set": "mute"}),
    ("get", "/api/remotecontrol", {"command": "116"}),
    ("get", "/file", {"action": "delete", "file": "/etc/x"}),
    ("get", "/api/mediaplayerlist?path=playlist", {}),  # opens the player on the screen
    ("get", "/api/../api/zap", {}),
    ("get", "/api/about/../zap", {}),
    ("get", "/api/%7aap", {}),
    ("get", "/a page of a plugin", {}),
    ("post", "/api/about", {}),
]


@pytest.mark.parametrize(("method", "path", "arguments"), CHANGING)
def test_openwebif_only_reads_in_a_safe_test(round, method, path, arguments):
    one = round(SAFE)
    web = Web(one.place)
    with pytest.raises(PermissionError, match='impact="reversible"'):
        getattr(web, method)(path, **arguments)
    assert web.sent == []
    one.finish()


def test_openwebif_may_change_things_in_a_reversible_test(round):
    one = round()
    web = Web(one.place)
    for method, path, arguments in CHANGING:
        getattr(web, method)(path, **arguments)
    assert len(web.sent) == len(CHANGING)
    one.finish()


@pytest.mark.parametrize(
    ("path", "arguments"),
    [
        ("/api/about", {}),
        ("/web/about", {}),
        ("/api/powerstate", {}),
        ("/api/vol", {}),
        ("/api/epgservice", {"sRef": "1:0:1:1:1:1:1:0:0:0:"}),
        ("/api/timerlist?x=1", {}),
        ("/api/settings/", {}),
    ],
)
def test_openwebif_reads_in_a_safe_test(round, path, arguments):
    one = round(SAFE)
    web = Web(one.place)
    web.get(path, **arguments)
    assert web.sent == [path]
    one.finish()


def test_a_disruptive_test_is_refused(receiver, place):
    with pytest.raises(NoResult, match="runs no such tests"):
        place().prepare(Needs(impact=Impact.DISRUPTIVE), "test_it")
    assert receiver.calls == []


def test_a_copy_over_a_file(receiver, round):
    """The file itself stays as it is, so a restart in the middle does no harm."""
    path = receiver.root / "etc/resolv.conf"
    one = round()
    one.place.cover("/etc/resolv.conf")
    one.place.cover("/etc/resolv.conf")
    one.place.write("/etc/resolv.conf", b"nameserver 192.0.2.53\n")

    assert one.place.read("/etc/resolv.conf") == b"nameserver 192.0.2.53\n"
    below = path.with_name("resolv.conf.below")
    assert below.read_text() == "nameserver 198.51.100.1\n"
    one.finish()

    assert path.read_text() == "nameserver 198.51.100.1\n"
    assert not below.exists()
    assert "resolv" not in (receiver.root / "proc/mounts").read_text()


def test_write_after_something_else_wrote_to_the_copy(receiver, round):
    """What is in the copy by then is not the original, and must not be put back."""
    path = receiver.root / "etc/resolv.conf"
    one = round()
    one.place.cover("/etc/resolv.conf")
    one.place.run(["sh", "-c", "echo 'nameserver 192.0.2.1' >/etc/resolv.conf"])
    one.place.write("/etc/resolv.conf", b"nameserver 192.0.2.53\n")
    one.finish()

    assert path.read_text() == "nameserver 198.51.100.1\n"


def test_after_a_restart_of_the_receiver_the_copy_is_gone(receiver, round):
    one = round()
    one.place.cover("/etc/resolv.conf")
    path = receiver.root / "etc/resolv.conf"
    path.unlink()
    path.with_name("resolv.conf.below").rename(path)
    mounts = receiver.root / "proc/mounts"
    mounts.write_text("".join(mounts.read_text().splitlines(True)[:-1]))

    one.finish()
    assert path.read_text() == "nameserver 198.51.100.1\n"


@pytest.mark.parametrize(("path", "why"), [("/etc/none", "no such file"), ("/tmp/a b", "space")])
def test_what_cannot_be_covered(receiver, round, path, why):
    receiver.file("tmp/a b", "x")
    one = round()
    with pytest.raises(RuntimeError, match=why):
        one.place.cover(path)
    one.finish()


def test_tasks_by_the_clock_are_off_during_the_test(receiver, round):
    crond = receiver.root / "proc/4999400/comm"
    assert crond.exists()
    one = round()
    assert not crond.exists()
    one.finish()

    assert crond.exists()
    assert (receiver.home / "crond").read_text() == "stop\nstart\n"


def test_a_cron_without_a_script(receiver, round):
    """It is a real process here: a script that is called crond, and waits."""
    (receiver.root / "etc/init.d/crond").unlink()
    (receiver.root / "proc/4999400/comm").unlink()
    program = receiver.home / "crond"
    program.write_text("#!/bin/sh\nread nothing\n")
    program.chmod(0o755)
    process = subprocess.Popen([program, "100"], stdin=subprocess.PIPE)
    Thread(target=process.wait, daemon=True).start()
    folder = receiver.root / f"proc/{process.pid}"
    folder.mkdir()
    for name in ("comm", "cmdline"):
        (folder / name).symlink_to(f"/proc/{process.pid}/{name}")
    try:
        one = round()
        assert process.wait(5) == -signal.SIGTERM
        again = receiver.root / "proc/4999400/comm"
        program.write_text(f"echo $* >{receiver.home}/words; echo crond >{again}\n")
        one.finish()
    finally:
        process.kill()

    assert (receiver.home / "words").read_text() == "100\n"


def test_a_cron_that_does_not_come_back(receiver, round):
    one = round()
    script = receiver.root / "etc/init.d/crond"
    script.write_text("#!/bin/sh\nexit 1\n")

    with pytest.raises(NoResult, match="not put back: crond") as caught:
        one.finish()
    assert caught.value.reason is Reason.NOT_RESTORED


def test_standby_comes_back(receiver, round):
    receiver.file("proc/stb/avs/0/input", "aux\n")
    one = round()
    one.place.restart()
    assert (receiver.root / "proc/stb/avs/0/input").read_text() == "encoder\n"
    one.finish()

    assert (receiver.root / "proc/stb/avs/0/input").read_text() == "aux\n"


def test_too_little_room(receiver, round):
    (receiver.home / "df").write_text("Filesystem x\n/dev/root 100200 90000 10200 90% /\n")
    lines = settings(receiver)

    with pytest.raises(NoResult, match="too little room"):
        round(min_free_mb=1)

    assert not (receiver.root / VAULT).exists()
    assert settings(receiver) == lines


def test_a_copy_that_is_not_complete(receiver, round):
    """Then nothing changes: what has no copy would look like a new file."""
    before, lines = files(receiver), settings(receiver)
    receiver.program("cp", 'case "$*" in *lamedb*) ;; *) exec /bin/cp "$@" ;; esac')

    with pytest.raises(NoResult, match="not every file was copied"):
        round()

    assert files(receiver) == before
    assert settings(receiver) == lines
    assert not (receiver.home / "starts.jsonl").exists()


def test_content_that_does_not_come_back_is_noticed(receiver, round):
    one = round()
    one.place.write("/etc/hostname", b"other")
    (copy,) = (receiver.root / VAULT).glob("*/files/**/etc/hostname")
    copy.write_text("damaged")

    with pytest.raises(NoResult, match="not put back: .*/etc/hostname") as caught:
        one.finish()

    assert caught.value.reason is Reason.NOT_RESTORED
    assert copy.exists()  # for somebody who looks at it


@pytest.fixture
def old_md5sum(receiver):
    """That of some images only calculates: it has no `-c`."""
    receiver.program(
        "md5sum",
        'case $1 in -*) echo "md5sum: invalid option -- c" >&2; exit 1 ;; esac\n'
        'PATH=${PATH#*:} exec md5sum "$@"',
    )


def test_damage_is_noticed_without_md5sum_c(old_md5sum, receiver, round):
    test_content_that_does_not_come_back_is_noticed(receiver, round)


def test_a_file_that_changes_during_the_copy_is_noticed(old_md5sum, receiver, round):
    """The program wrote it in the meantime, so the copy may be half of it."""
    receiver.program(
        "cp",
        'PATH=${PATH#*:}; cp "$@"; case "$*" in *lamedb*) echo more >>"$2" ;; esac',
    )
    with pytest.raises(NoResult, match="this changed while copying: /etc/enigma2/lamedb"):
        round()


def test_a_file_enigma2_writes_itself_is_left_out_of_the_copy(receiver, round):
    """The weather file refreshes on its own; a change in it is no news, not a fault."""
    receiver.file("etc/enigma2/MetrixWeather.dat", "old")
    one = round()
    one.place.write("/etc/enigma2/MetrixWeather.dat", b"fresh")
    one.finish()
    assert (receiver.root / "etc/enigma2/MetrixWeather.dat").read_bytes() == b"fresh"


def test_installing_without_md5sum_c(old_md5sum, receiver, round):
    before = files(receiver)
    one = round()
    one.place.stop_program()
    one.place._undo.install({"/usr/share/enigma2/new file": (b"new", 0o644)})
    assert (receiver.root / "usr/share/enigma2/new file").read_text() == "new"
    one.finish()
    assert files(receiver) == before


def test_installing_what_does_not_arrive(old_md5sum, receiver, round):
    one = round()
    one.place.stop_program()
    receiver.program("tar", ":")
    with pytest.raises(OSError, match="not in their place: /usr/share/enigma2/new"):
        one.place._undo.install({"/usr/share/enigma2/new": (b"new", 0o644)})
    one.finish()


def test_enigma2_that_does_not_stop(receiver, round):
    one = round()
    receiver.program("sleep", ":")
    receiver.program("init", ":")

    with pytest.raises(NoResult, match="enigma2 does not stop"):
        one.finish()


# A round that was cut off


def cut_off(round):
    """Leave it as when the computer stops: nothing is released."""
    one = round()
    one.place.write("/etc/enigma2/lamedb", b"other")
    one.place.write("/etc/hostname", b"other")
    one.place.cover("/etc/resolv.conf")
    one.place._lock.keeper.stop()
    one.place._round.leave()
    return one


@pytest.mark.parametrize("needs", [SAFE, CHANGES])
def test_the_next_round_puts_it_back(receiver, round, needs):
    before, lines = files(receiver), settings(receiver)
    cut_off(round)
    assert files(receiver) != before

    one = round(needs)
    first, second = one.place._remarks
    assert "that is put back now" in first
    assert second.endswith("everything is as it was before that round")
    assert (receiver.root / "etc/hostname").read_text() == "hiddentv\n"
    one.finish()

    assert files(receiver) == before
    assert settings(receiver) == lines


def test_another_computer_puts_it_back(receiver, round, place, visit):
    receiver.file("proc/stb/avs/0/input", "aux\n")
    before = files(receiver)
    cut_off(round)
    receiver.set_uptime(5000 + 15 * 60 + 1)

    other = visit(place("bob"), SAFE)
    other.start()
    other.finish()

    assert files(receiver) == before
    assert (receiver.root / "proc/stb/avs/0/input").read_text() == "aux\n"
    assert any("that is put back now" in remark for remark in other.remarks)


def test_after_our_start_the_next_test_waits(receiver, round, monkeypatch):
    """enigma2 changes things by itself at first; that must not make it unhealthy."""
    cut_off(round)
    waited = []
    monkeypatch.setattr(health, "JUST_STARTED", 50)
    monkeypatch.setattr(module.time, "sleep", waited.append)

    one = round(SAFE)
    one.finish()

    assert 40 < max(waited) <= 50


def test_by_hand(receiver, round):
    before = files(receiver)
    cut_off(round)
    (script,) = (receiver.root / VAULT).glob("*/restore.sh")

    done = subprocess.run(
        ["sh", script],
        env={"PATH": f"{receiver.home}/bin:/usr/bin:/bin", "HOME": f"{receiver.root}/"},
    )

    assert done.returncode == 0
    shutil.rmtree(receiver.root / VAULT)
    assert files(receiver) == before


def test_not_while_somebody_records(receiver, round, place, visit):
    cut_off(round)
    (enigma2,) = (
        path.parent for path in receiver.root.glob("proc/*/comm") if "enigma2" in path.read_text()
    )
    (enigma2 / "fd").mkdir(exist_ok=True)
    (enigma2 / "fd/42").symlink_to(receiver.root / "media/hdd/movie/film.ts")
    (enigma2 / "fdinfo").mkdir(exist_ok=True)
    (enigma2 / "fdinfo/42").write_text("pos:\t1\nflags:\t0100001\n")

    one = visit(place(), SAFE)
    with pytest.raises(NoResult, match="busy: .*a recording is running"):
        one.start()
    one.finish()

    assert (receiver.root / "etc/hostname").read_text() == "other"
    assert (receiver.root / VAULT).exists()


def test_after_a_day_somebody_must_look(receiver, round, ssh):
    cut_off(round)
    (id,) = left_behind(ssh)
    (receiver.root / VAULT / id / "begin").write_text("1000\n")

    with pytest.raises(NoResult, match=f"more than a day ago.*sh /{VAULT}/{id}/restore.sh"):
        round()
    assert (receiver.root / "etc/hostname").read_text() == "other"


def test_cut_off_before_the_copy_was_complete(receiver, ssh):
    lines = settings(receiver)
    undo = Undo(ssh, "abc", Enigma2())
    undo.begin()
    (receiver.root / undo.folder.lstrip("/") / "ready").unlink()
    (receiver.root / undo.folder.lstrip("/") / "files/etc/enigma2/settings").unlink(missing_ok=True)

    undo.restore()

    assert settings(receiver) == lines
    assert not (receiver.root / VAULT).exists()


def test_the_receiver_is_lost_before_the_restore(receiver, round):
    before = files(receiver)
    one = round()
    one.place.write("/etc/hostname", b"other")
    receiver.fault("down")
    with pytest.raises(NoResult):
        one.finish()
    receiver.repair("down")

    two = round(SAFE)
    two.finish()

    assert files(receiver) == before


# A file that travels


def test_half_a_file_never_counts(ssh, receiver):
    ssh.put("/tmp/file", b"x" * 100_000)
    assert (receiver.root / "tmp/file").read_bytes() == b"x" * 100_000
    receiver.program("md5sum", "echo 0  -")

    with pytest.raises(OSError, match="did not arrive"):
        ssh.put("/tmp/file", b"y")
    assert (receiver.root / "tmp/file").read_bytes() == b"x" * 100_000
    assert not (receiver.root / "tmp/file.part").exists()
