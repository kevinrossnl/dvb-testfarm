# SPDX-License-Identifier: GPL-2.0-or-later
"""The receiver as a place: whole rounds, from lock to release."""

import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import xml.etree.ElementTree as ElementTree
from importlib.metadata import entry_points

import pytest

from dvb_testfarm import lock as lock_module
from dvb_testfarm import rounds
from dvb_testfarm.config import ConfigError, parse_config
from dvb_testfarm.needs import Impact, Needs
from dvb_testfarm.outcome import NoResult, Reason
from dvb_testfarm.places.base import ForbiddenAction, Result, Visit, build_places
from dvb_testfarm.places.receiver import ReceiverPlace
from dvb_testfarm.secrets import SecretStore

from .conftest import ADDRESS, SETTINGS

LOCK = "media/hdd/dvb-testfarm.lock"
SAFE = Needs(impact=Impact.SAFE)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(lock_module, "POLL", 0.1)


@pytest.fixture
def devices(keys, tmp_path):
    """The content of devices.yaml. `computer` stands for one with its own disk."""

    def make(computer="alice", settings=None, **fields):
        return {
            "devices": {
                "test-receiver": {
                    "kind": "receiver",
                    "address": ADDRESS,
                    "role": "free",
                    "max_wait": 0,
                    **fields,
                    "settings": {
                        "key_file": str(keys / "login"),
                        "known_hosts": str(keys / "known_hosts"),
                        "lock_dir": "/media/hdd",
                        "owner": computer,
                        "work_dir": str(tmp_path / f"work of {computer}"),
                        **(settings or {}),
                    },
                }
            }
        }

    return make


@pytest.fixture
def place(devices, receiver):
    def make(*arguments, **more):
        config = parse_config(devices(*arguments, **more))
        (place,) = build_places(config, {"receiver": ReceiverPlace}, SecretStore({}))
        return place

    return make


def visit(place):
    said = []
    return Visit(place, SAFE, "test_it", said.append, lambda title, text: said.append(text))


def work_files(tmp_path, computer="alice"):
    folder = tmp_path / f"work of {computer}/test-receiver"
    return sorted(path.name for path in (folder / "rounds").iterdir())


def test_it_is_registered():
    (entry,) = entry_points(group="dvb_testfarm.places", name="receiver")
    assert entry.load() is ReceiverPlace
    assert ReceiverPlace.receiver


# Whole rounds


def test_a_safe_round_leaves_nothing_behind(receiver, place, tmp_path):
    before = receiver.everything()
    round = visit(place())

    versions = round.start()
    assert "owner=alice\n" in (receiver.root / LOCK).read_text()
    round.finish()

    assert versions == {
        "version": "1.2+git100+0abcdef123-r0",
        "commit": "0abcdef123",
        "image": "example 1.2 3",
        "drivers": "20260102",
    }
    assert round.remarks == []
    assert receiver.everything() == before
    assert work_files(tmp_path) == []


def test_only_the_lock_is_written_during_a_round(receiver, place):
    before = receiver.everything()
    round = visit(place())
    round.start()

    during = receiver.everything()
    assert set(during) - set(before) == {LOCK}
    assert {name: during[name] for name in before} == before
    round.finish()


def test_two_computers(receiver, place):
    first, second = visit(place("alice")), visit(place("bob"))
    first.start()

    with pytest.raises(NoResult, match="busy: test-receiver is used by alice until") as caught:
        second.start()
    assert caught.value.reason is Reason.BUSY
    second.finish()

    assert "owner=alice\n" in (receiver.root / LOCK).read_text()
    first.finish()
    third = visit(place("bob"))
    third.start()
    third.finish()


def test_a_difference_is_named_and_not_shown(receiver, place, tmp_path):
    round = visit(place())
    round.start()
    receiver.file("etc/enigma2/settings", SETTINGS.replace("expert", "simple"))

    with pytest.raises(NoResult) as caught:
        round.finish()

    assert caught.value.reason is Reason.NOT_RESTORED
    assert "setting:config.usage.setup_level (changed)" in caught.value.detail
    assert "simple" not in caught.value.detail and "expert" not in caught.value.detail
    assert not (receiver.root / LOCK).exists()
    assert work_files(tmp_path) == []  # it was reported


def test_an_expected_change_with_a_reason(receiver, place):
    settings = {"expected_changes": ["setting:config.plugins.*.last because it counts"]}
    round = visit(place(settings=settings))
    round.start()
    receiver.add("etc/enigma2/settings", "config.plugins.example.last=5\n")

    round.finish()


def test_new_errors_are_remarks(receiver, place):
    known = ["*known problem* because example/plugin#1"]
    round = visit(place(settings={"known_messages": known}))
    round.start()
    receiver.add("var/log/messages", "kernel: segfault at 0\nkernel: Oops: known problem\n")

    round.finish()

    assert round.remarks == ["new error in messages: kernel: segfault at 0"]


def test_host_names_and_own_words_stay_out_of_the_logs(receiver, place, keys):
    (keys / "known_hosts").write_text("tv-hidden ssh-ed25519 RECEIVERKEY\n")
    round = visit(place(address="tv-hidden", settings={"private_words": ["Aunt Jo"]}))
    round.start()
    receiver.add("var/log/messages", "kernel: Oops: aunt jo at tv-hidden\n")

    round.finish()

    assert round.remarks == ["new error in messages: kernel: Oops: *** at ***"]


@pytest.mark.parametrize("policy", ["set-aside", "warn", "recover"])
def test_a_recording_stops_the_round_whatever_the_settings(receiver, place, policy):
    receiver.record()
    round = visit(place(on_unhealthy=policy))

    with pytest.raises(NoResult, match="busy: .*a recording is running"):
        round.start()
    round.finish()

    assert round.unhealthy is None  # a next test may try again
    assert not (receiver.root / LOCK).exists()


def test_unhealthy(receiver, place):
    receiver.file("proc/321/comm", "other\n")
    round = visit(place())

    with pytest.raises(NoResult, match="unhealthy: .*enigma2 is not running"):
        round.start()
    round.finish()

    assert not (receiver.root / LOCK).exists()


def test_unknown_host_key(receiver, place, keys):
    (keys / "known_hosts").write_text(f"{ADDRESS} ssh-ed25519 OTHER\n")
    before = receiver.everything()
    round = visit(place())

    with pytest.raises(NoResult, match="connection: .*host key"):
        round.start()
    round.finish()

    assert receiver.everything() == before


def test_a_disruptive_test_is_refused(receiver, place):
    needs = Needs(impact=Impact.DISRUPTIVE)

    with pytest.raises(NoResult, match="no such tests") as caught:
        place().prepare(needs, "test_it")

    assert not caught.value.repeat
    assert receiver.calls == []


# A round that was cut off

CUT_OFF = """
import json, os, signal, sys, threading, time
from dvb_testfarm.config import parse_config
from dvb_testfarm.needs import Impact, Needs
from dvb_testfarm.places.base import Visit, build_places
from dvb_testfarm.places.receiver import ReceiverPlace
from dvb_testfarm.secrets import SecretStore

config = parse_config(json.loads(sys.argv[1]))
(place,) = build_places(config, {"receiver": ReceiverPlace}, SecretStore({}))
if sys.argv[2] == "prepare":
    place.prepare(Needs(impact=Impact.SAFE), "test_old")
elif sys.argv[2] == "command":
    Visit(place, Needs(impact=Impact.SAFE), "test_old", print, print).start()
    def kill():
        while not os.path.exists(os.environ["FAKE_RECEIVER"] + "/root/tmp/started"):
            time.sleep(0.05)
        os.kill(os.getpid(), signal.SIGKILL)
    threading.Thread(target=kill, daemon=True).start()
    place.run(["sh", "-c", "touch /tmp/started; sleep 95"])
else:
    Visit(place, Needs(impact=Impact.SAFE), "test_old", print, print).start()
os.kill(os.getpid(), signal.SIGKILL)
"""


def cut_off(devices, step="start"):
    done = subprocess.run(
        [sys.executable, "-c", CUT_OFF, json.dumps(devices), step], capture_output=True, text=True
    )
    assert done.returncode == -signal.SIGKILL, done.stderr


def test_the_next_round_finishes_it(receiver, devices, place, tmp_path):
    cut_off(devices())
    assert "owner=alice\n" in (receiver.root / LOCK).read_text()
    receiver.file("etc/enigma2/lamedb", "other")
    round = visit(place())

    round.start()
    assert work_files(tmp_path) != []
    round.finish()

    assert round.remarks == [
        "the earlier round of test_old was cut off; its lock is cleaned up; this is not as it"
        " was before that round: file:/etc/enigma2/lamedb (changed)"
    ]
    assert not (receiver.root / LOCK).exists()
    assert work_files(tmp_path) == []


def test_a_cut_off_round_without_differences(devices, place):
    cut_off(devices())
    round = visit(place())
    round.start()
    round.finish()

    (remark,) = round.remarks
    assert remark.endswith("everything is as it was before that round")


def test_a_command_of_a_cut_off_round_is_stopped(receiver, devices, place):
    cut_off(devices(), "command")
    assert receiver.processes()
    round = visit(place())
    round.start()
    round.finish()

    assert receiver.processes() == []


def test_cut_off_before_the_state_was_recorded(devices, place):
    cut_off(devices(), "prepare")
    round = visit(place())
    round.start()
    round.finish()

    (remark,) = round.remarks
    assert remark.endswith("it had not started the test yet")


def test_another_computer_waits_until_the_lock_expires(receiver, devices, place, tmp_path):
    cut_off(devices("alice"))
    round = visit(place("bob"))
    with pytest.raises(NoResult, match="used by alice"):
        round.start()
    round.finish()

    receiver.set_uptime(5000 + 15 * 60 + 1)
    round = visit(place("bob"))
    round.start()
    round.finish()

    assert round.remarks == ["a round of alice was never finished; its lock had expired"]
    # The computer of alice still has the state from before.
    assert any(name.endswith(".json") for name in work_files(tmp_path))
    round = visit(place("alice"))
    round.start()
    round.finish()
    assert "was cut off" in round.remarks[0]


def test_a_receiver_that_is_lost_halfway(receiver, place, tmp_path):
    round = visit(place())
    round.start()
    receiver.fault("down")
    with pytest.raises(NoResult) as caught:
        round.finish()
    assert caught.value.reason is Reason.NOT_RESTORED
    assert any(name.endswith(".json") for name in work_files(tmp_path))
    receiver.repair("down")
    assert (receiver.root / LOCK).exists()

    round = visit(place())
    round.start()
    round.finish()

    assert "was cut off" in round.remarks[0]
    assert not (receiver.root / LOCK).exists()


def test_a_receiver_that_never_answered(receiver, place, tmp_path):
    receiver.fault("down")
    round = visit(place())

    with pytest.raises(NoResult, match="does not answer"):
        round.start()
    round.finish()

    assert work_files(tmp_path) == []


# The backup


def test_one_backup_per_run(place, tmp_path):
    one = place()
    for _ in range(2):
        round = visit(one)
        round.start()
        round.finish()

    (path,) = (tmp_path / "work of alice/test-receiver/backups").iterdir()
    with tarfile.open(path) as archive:
        text = b"".join(archive.extractfile(member).read() for member in archive)
    assert b"hunter2" not in text


def test_nothing_secret_on_this_computer(place, tmp_path, monkeypatch):
    class Clock:  # a moment with the digits of the pin in it, as happens by chance
        time = staticmethod(lambda: 1_798_384_711)

    monkeypatch.setattr(rounds, "time", Clock)
    round = visit(place())
    round.start()
    for path in (tmp_path / "work of alice").rglob("*.json"):
        # A fingerprint is random: by chance it may hold any digits, also "4711". So may a
        # longer number, such as the time or that of a file; a pin stands on its own.
        text = re.sub("[0-9a-f]{16,}", "", path.read_text())
        assert not re.search(r"hunter2|(?<!\d)4711(?!\d)|somebody|expert", text)
    round.finish()


# Settings


@pytest.mark.parametrize("name", ["expected_changes", "known_messages"])
@pytest.mark.parametrize("value", ["setting:x", " because y", 5])
def test_a_reason_is_required(place, name, value):
    with pytest.raises(ConfigError, match=rf"test-receiver.settings.{name}\[0\]: must be"):
        place(settings={name: [value]})


@pytest.mark.parametrize(
    ("settings", "text"),
    [
        ({"key_file": "/none/key"}, "settings.key_file: there is no such file"),
        ({"known_hosts": "relative"}, "settings.known_hosts: must be a full path"),
        ({"work_dir": "relative"}, "settings.work_dir: must be a full path"),
        ({"lock_dir": "relative"}, "settings.lock_dir: must be a full path"),
        ({"lock_minutes": 0}, "settings.lock_minutes: must be 1 or more"),
    ],
)
def test_wrong_settings(receiver, place, settings, text):
    with pytest.raises(NoResult) as caught:
        place(settings=settings).prepare(SAFE, "test_it")

    assert text in caught.value.detail
    assert caught.value.reason is Reason.ERROR and not caught.value.repeat
    assert receiver.calls == []


@pytest.mark.parametrize("missing", ["key_file", "known_hosts"])
def test_missing_settings(receiver, devices, missing):
    data = devices()
    del data["devices"]["test-receiver"]["settings"][missing]
    (place,) = build_places(parse_config(data), {"receiver": ReceiverPlace}, SecretStore({}))

    with pytest.raises(NoResult, match=f"settings.{missing}: is missing"):
        place.prepare(SAFE, "test_it")


def test_no_address():
    (device,) = parse_config({"devices": {"a": {"kind": "receiver"}}}).devices

    with pytest.raises(NoResult, match="address: is missing"):
        ReceiverPlace(device).prepare(SAFE, "test_it")


def test_work_dir_inside_git_is_refused(place, tmp_path):
    (tmp_path / "repo/.git").mkdir(parents=True)

    with pytest.raises(NoResult, match="settings.work_dir: is inside a git repository"):
        place(settings={"work_dir": str(tmp_path / "repo/work")}).prepare(SAFE, "test_it")


# What a test can do


def test_run(place):
    assert place().run(["sh", "-c", "echo out; echo err >&2; exit 3"]) == Result(
        3, "out\n", "err\n"
    )
    assert place().run(["printf", "%s|", "a b", "$HOME", "it's", "*"]).stdout == "a b|$HOME|it's|*|"


def test_run_takes_a_list(place):
    with pytest.raises(TypeError, match="list of words"):
        place().run("uname -m")


def test_run_takes_too_long(place):
    with pytest.raises(TimeoutError):
        place().run(["sleep", "96.5"], timeout=1)


def test_run_and_what_is_forbidden(place):
    with pytest.raises(ForbiddenAction):
        place(forbidden=["reboot"]).run(["/sbin/reboot"])


def test_read(receiver, place):
    receiver.file("etc/example", "x")
    (receiver.root / "etc/example").write_bytes(b"\x00\xff\n")

    assert place().read("/etc/example") == b"\x00\xff\n"
    with pytest.raises(FileNotFoundError):
        place().read("/etc/none")
    with pytest.raises(IsADirectoryError):
        place().read("/etc/enigma2")


@pytest.mark.parametrize(
    "path", ["/etc/enigma2/example/account.token", "/etc/enigma2/settings", "/etc/shadow"]
)
def test_read_refuses_secrets(receiver, place, path):
    receiver.file("etc/shadow", "root:x:1::::::\n")
    with pytest.raises(PermissionError, match="secret") as caught:
        place().read(path)

    assert "hunter2" not in str(caught.value)


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("/etc/auto.network", "films -fstype=cifs,rw,user=somebody,pass=hunter2 ://192.0.2.9/x"),
        ("/etc/fstab", "//192.0.2.9/x /media/net cifs username=somebody,password=hunter2 0 0"),
        ("/etc/example/account.conf", "token: hunter2"),
        ("/etc/enigma2/settings", "config.example.login=hunter2"),
    ],
)
def test_read_refuses_the_login_of_network_storage(receiver, place, path, text):
    receiver.file(path[1:], text + "\n")

    with pytest.raises(PermissionError, match="secret") as caught:
        place().read(path)

    assert "hunter2" not in str(caught.value)


def test_write_is_refused_outside_a_reversible_test(receiver, place):
    before = receiver.everything()

    with pytest.raises(PermissionError, match='impact="reversible"'):
        place().write("/tmp/example", b"text")

    assert receiver.everything() == before


def test_a_lost_connection_is_no_failure_of_the_test(receiver, place):
    receiver.fault("down")
    with pytest.raises(NoResult) as caught:
        place().read("/etc/issue")
    assert caught.value.reason is Reason.CONNECTION


# With pytest, as a user does


def test_with_pytest(receiver, devices, tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "devices.yaml").write_text(json.dumps(devices()))
    (folder / "test_it.py").write_text(
        "import pytest\n"
        "@pytest.mark.dut('receiver', impact='safe')\n"
        "def test_it(dut):\n"
        "    assert dut.run(['true']).code == 0\n"
        f"    open({str(receiver.root / 'var/log/messages')!r}, 'a').write('kernel: Oops: 1\\n')\n"
    )

    done = subprocess.run(
        [sys.executable, "-m", "pytest", "--junitxml=junit.xml", "-p", "no:cacheprovider"],
        cwd=folder,
        capture_output=True,
        text=True,
        env=dict(os.environ),
    )

    assert done.returncode == 0, done.stdout
    assert "test_it.py::test_it: test-receiver: new error in messages: kernel: Oops: 1" in (
        done.stdout
    )
    assert ADDRESS not in done.stdout
    properties = {
        one.get("name"): one.get("value")
        for one in ElementTree.parse(folder / "junit.xml").iter("property")
    }
    assert properties["dut.outcome"] == "passed"
    assert properties["dut.remarks"] == "new error in messages: kernel: Oops: 1"
    assert not (receiver.root / LOCK).exists()
