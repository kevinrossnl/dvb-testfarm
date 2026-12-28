# SPDX-License-Identifier: GPL-2.0-or-later
"""A test in a test image, and whatever can go wrong on the way there and back."""

import json
import signal
import subprocess
import sys
import threading

import pytest

from dvb_testfarm.config import ConfigError
from dvb_testfarm.modules import multiboot, power
from dvb_testfarm.modules.multiboot import MultibootReceiver
from dvb_testfarm.needs import Impact, Need, Needs
from dvb_testfarm.outcome import NoResult, Reason
from dvb_testfarm.places.base import ForbiddenAction, Visit
from dvb_testfarm.systems import enigma2

DISRUPTIVE = Needs(impact=Impact.DISRUPTIVE, does="Starts a test image")
SAFE = Needs(impact=Impact.SAFE)
LOCK = "media/hdd/dvb-testfarm.lock"

# Whole rounds take long. test_shells.py has the scripts in busybox too.
pytestmark = pytest.mark.parametrize("receiver", ["sh"], indirect=True)


def visit(place, needs=DISRUPTIVE):
    said = []
    round = Visit(place, needs, "test_it", said.append, lambda title, text: said.append(text))
    round.said = said
    place.say = said.append
    return round


def needs(*texts):
    return Needs(must=tuple(map(Need.parse, texts)), impact=Impact.DISRUPTIVE, does="x")


@pytest.fixture
def same_startup(multi):
    """Whatever a test here does: no file that chooses an image may change, not even its time."""
    before = multi.startup()
    yield
    after = multi.startup()
    assert after["STARTUP"] == before["STARTUP"]
    assert after == before
    assert not multi.once.exists()


def clean(multi):
    return (
        multi.running == "0"
        and not multi.note.exists()
        and not multi.once.exists()
        and not (multi.root / LOCK).exists()
    )


# The whole way


@pytest.mark.usefixtures("same_startup")
def test_a_test_runs_in_the_test_image(multi, place):
    before = multi.receiver.everything()
    device = place()
    round = visit(device)

    versions = round.start()
    assert multi.running == "1"
    assert versions["image"] == "other 1.0"
    assert device.slot == 1
    assert "distro='other'" in device.read("/usr/lib/enigma.info").decode()
    assert "slot=1\n" in multi.note.read_text()
    round.finish()

    assert clean(multi)
    assert multi.boot["slots_started"] == ["1", "0"]
    after = multi.receiver.everything()
    changing = {"proc/cmdline", "proc/uptime", "proc/sys/kernel/random/boot_id"}
    assert {name for name in before if before[name] != after.get(name)} <= changing


@pytest.mark.usefixtures("same_startup")
def test_a_failed_test_also_ends_in_the_default_image(multi, place):
    device = place()
    round = visit(device)
    round.start()
    multi.receiver.file("etc/enigma2/settings", "a test image is nobody's\n")
    multi.receiver.add("var/log/messages", "kernel: segfault at 0\n")

    round.finish()  # the core does this after a failure as well

    assert clean(multi)
    assert "expert" in (multi.root / "etc/enigma2/settings").read_text()
    assert any("segfault" in text for text in round.said)  # its logs came first


@pytest.mark.usefixtures("same_startup")
def test_a_safe_test_stays_where_it_is(multi, place):
    round = visit(place(), SAFE)
    round.start()
    round.finish()

    assert multi.boot["starts"] == 0


@pytest.mark.usefixtures("same_startup")
def test_twice(multi, place):
    device = place(settings={"test_slots": [1, 2]})
    for text, slot in (("multiboot.slot=2", "2"), ("multiboot.image=Other", "1")):
        round = visit(device, needs(text))
        round.start()
        assert multi.running == slot
        round.finish()
        assert clean(multi)


def test_what_a_place_offers(place):
    device = place(settings={"test_slots": [2]})

    assert device.has(Need.parse("multiboot"))
    assert device.has(Need.parse("multiboot.slot=2"))
    assert not device.has(Need.parse("multiboot.slot=1"))
    assert not place(settings={"test_slots": []}).has(Need.parse("multiboot"))


def test_what_is_in_the_slots(place):
    device = place()

    assert device.slots() == {1: "other 1.0", 2: "third 2.0"}


# A power cut


@pytest.mark.usefixtures("same_startup")
def test_a_power_cut_during_the_test(multi, place):
    device = place()
    round = visit(device)
    round.start()
    multi.power_cut()
    assert multi.running == "0"

    # What the test still does was meant for the test image.
    with pytest.raises(NoResult, match="started again during the test") as caught:
        device.run(["touch", "/etc/enigma2/lamedb.new"])
    assert not caught.value.repeat
    assert not (multi.root / "etc/enigma2/lamedb.new").exists()
    with pytest.raises(NoResult, match="started again during the test"):
        device.read("/etc/image-version")
    round.finish()

    assert clean(multi)
    assert multi.boot["starts"] == 2  # there was no need for another
    assert any("started its default image during the test" in text for text in round.remarks)


@pytest.mark.usefixtures("same_startup")
def test_a_power_cut_before_the_disk_knew_that_the_file_was_gone(multi, place):
    round = visit(place())
    multi.set(keeps_once=2)  # during the start, and once more after it

    with pytest.raises(NoResult, match="STARTUP_ONCE is still there"):
        round.start()
    round.finish()

    assert clean(multi)


@pytest.mark.usefixtures("same_startup")
def test_a_power_cut_after_the_file_was_written(multi, devices, place):
    """The computer is gone, and the receiver never got to the restart."""
    cut_off(devices(), "before the restart")
    assert multi.once.exists() and multi.running == "0"
    multi.power_cut()  # so now it starts the test image, with nobody there
    assert multi.running == "1"

    round = visit(place(), SAFE)
    round.start()
    assert multi.running == "0"
    round.finish()

    assert clean(multi)


# A computer that disappears

CUT_OFF = """
import json, os, signal, sys
from dvb_testfarm.config import parse_config
from dvb_testfarm.modules import multiboot, power
from dvb_testfarm.needs import Impact, Needs
from dvb_testfarm.places.base import Visit, build_places
from dvb_testfarm.secrets import SecretStore

def die(*arguments):
    os.kill(os.getpid(), signal.SIGKILL)

multiboot.PAUSE = 0.1
power.WRITING = power.WRITING.replace("sleep 3", "sleep 0.1")
Place = multiboot.MultibootReceiver
Place._asleep = lambda self: sys.argv[3] == "asleep"
if sys.argv[2] == "before the restart":
    Place._restart = die
if sys.argv[2] == "right after the restart":
    Place._wait_for_start = die
config = parse_config(json.loads(sys.argv[1]))
(place,) = build_places(config, {"multiboot-receiver": Place}, SecretStore({}))
Visit(place, Needs(impact=Impact.DISRUPTIVE, does="x"), "test_old", print, print).start()
die()
"""


def cut_off(devices, step="in the test", asleep="awake"):
    arguments = [json.dumps(devices), step, asleep]
    done = subprocess.run(
        [sys.executable, "-c", CUT_OFF, *arguments], capture_output=True, text=True
    )
    assert done.returncode == -signal.SIGKILL, done.stderr


@pytest.mark.usefixtures("same_startup")
@pytest.mark.parametrize("step", ["before the restart", "in the test"])
@pytest.mark.parametrize("next_test", [SAFE, DISRUPTIVE], ids=["safe", "disruptive"])
def test_the_next_round_brings_it_home(multi, devices, place, tmp_path, step, next_test):
    cut_off(devices(), step)
    assert multi.running == ("1" if step == "in the test" else "0")
    round = visit(place(), next_test)

    round.start()
    round.finish()

    assert clean(multi)
    first, second = round.remarks[:2]
    assert "cut off while it used slot 1; the receiver runs its default image again" in first
    assert "everything is as it was before that round" in second
    if step == "in the test":
        saved = list((tmp_path / "work of alice/test-receiver/logs").glob("*/*"))
        assert any("messages" in path.name for path in saved)


@pytest.mark.usefixtures("same_startup")
def test_another_computer_brings_it_home(multi, devices, place):
    cut_off(devices("alice"))
    round = visit(place("bob"), SAFE)
    with pytest.raises(NoResult, match="used by alice"):
        round.start()
    round.finish()
    assert multi.running == "1"  # it may still be busy

    multi.receiver.set_uptime(500 + 15 * 60 + 60)  # the lock was extended after the restart
    round = visit(place("bob"), SAFE)
    round.start()
    assert multi.running == "0"
    round.finish()
    assert clean(multi)


def test_standby_comes_back(multi, devices, place, monkeypatch):
    cut_off(devices(), asleep="asleep")
    calls = []
    monkeypatch.setattr(MultibootReceiver, "_sleep", lambda self: calls.append(multi.running))
    round = visit(place(), SAFE)
    round.start()
    round.finish()

    assert calls == ["0"]


def test_standby_is_asked_for_and_awaited(place, monkeypatch):
    answers, asked = [False, False, True], []

    class Web:
        def __init__(self, dut, **more):
            pass

        def get(self, path, **arguments):
            asked.append((path, arguments))

    device = place()
    monkeypatch.setattr(enigma2, "OpenWebif", Web)
    monkeypatch.setattr(MultibootReceiver, "_asleep", lambda self: answers.pop(0))
    device._sleep()

    assert asked == [("/api/powerstate", {"newstate": "5"})]
    assert answers == []


def test_an_image_that_somebody_chose_is_left_alone(multi, place):
    multi.once.write_text((multi.root / "boot/STARTUP_2").read_text())
    multi.power_cut()
    round = visit(place(), SAFE)
    round.start()
    round.finish()
    assert multi.running == "2"

    round = visit(place())
    with pytest.raises(NoResult, match="does not run its default image now"):
        round.start()
    round.finish()
    assert multi.running == "2" and multi.boot["starts"] == 1


# A start that fails


@pytest.fixture
def impatient(monkeypatch):
    monkeypatch.setattr(multiboot, "START_MINUTES", 0.02)


class Plug(power.Plug):
    def __init__(self, multi):
        self.multi, self.log = multi, []

    def is_on(self):
        return self.log[-1:] != [False]

    def switch(self, on):
        self.log.append(on)
        if on:
            self.multi.power_cut()
        else:
            (self.multi.home / "down").write_text("0")


@pytest.fixture
def quick_place(place):
    def make(**settings):
        device = place(settings=settings)
        del device.device.settings["start_minutes"]
        return device

    return make


@pytest.mark.usefixtures("impatient")
def test_a_kernel_that_hangs_without_a_plug(multi, quick_place):
    multi.set(hangs=["1"])
    before = multi.startup()
    round = visit(quick_place())

    with pytest.raises(NoResult, match="not back within"):
        round.start()
    with pytest.raises(NoResult, match="Switch the receiver off and on"):
        round.finish()

    # Honest: this is what cannot be repaired from a distance.
    multi.power_cut()
    assert multi.running is None and multi.once.exists()
    assert multi.startup()["STARTUP"] == before["STARTUP"]


@pytest.mark.usefixtures("impatient", "same_startup")
def test_a_receiver_that_cannot_restart_needs_the_plug(multi, quick_place, monkeypatch):
    plug = Plug(multi)
    monkeypatch.setattr(power, "plug_of", lambda device: plug)
    multi.set(cannot_restart=["1"])
    round = visit(quick_place())
    round.start()
    round.finish()

    assert plug.log == [False, True]
    assert clean(multi)
    assert any("switching its power off and on" in text for text in round.said)


@pytest.mark.usefixtures("same_startup")
def test_ctrl_c_during_the_start(multi, place, monkeypatch):
    device = place()
    monkeypatch.setattr(device, "_remember_kernel", interrupt)
    round = visit(device)
    with pytest.raises(KeyboardInterrupt):
        round.start()
    round.finish()

    assert clean(multi)


def interrupt(*arguments):
    raise KeyboardInterrupt


@pytest.mark.usefixtures("same_startup")
def test_an_unhealthy_test_image(multi, place, monkeypatch):
    device = place()
    healthy = device.health
    monkeypatch.setattr(device, "health", lambda: healthy() + ["broken"] * (device.slot == 1))
    round = visit(device)

    with pytest.raises(NoResult, match="broken"):
        round.start()
    assert multi.running == "1"
    round.finish()

    assert clean(multi)


def test_a_test_that_changes_startup(multi, place):
    round = visit(place())
    round.start()
    other = (multi.root / "boot/STARTUP_2").read_text()
    (multi.root / "boot/STARTUP").write_text(other)

    with pytest.raises(NoResult, match="STARTUP is not what it was") as caught:
        round.finish()

    assert caught.value.reason is Reason.NOT_RESTORED
    assert "linuxrootfs2" in caught.value.detail
    assert multi.running == "1"  # a restart would have gone to another image
    assert (multi.root / "boot/STARTUP").read_text() == other  # and nobody writes it
    assert multi.note.exists()


# What is refused, before anything is written


def refused(multi, round, match):
    before = multi.receiver.everything()
    with pytest.raises((NoResult, ForbiddenAction), match=match):
        round.start()
    round.finish()
    assert multi.boot["starts"] == 0
    assert multi.receiver.everything() == before


@pytest.mark.parametrize(
    "slot, why",
    [
        (0, "slot 0 is the way back"),
        (3, "does not say where slot 3 is"),
        ("1", "must be a whole number"),
    ],
)
def test_slots_that_are_no_test_slots(multi, place, slot, why):
    refused(multi, visit(place(settings={"test_slots": [slot]})), why)


def test_the_default_image_by_another_name(multi, place):
    line = (multi.root / "boot/STARTUP").read_text()
    multi.receiver.file("boot/STARTUP_1", line)
    refused(multi, visit(place()), "slot 1 is what STARTUP starts")


def test_a_host_key_that_nobody_checked(multi, place, keys):
    path = keys / "known_hosts"
    path.write_text(path.read_text().replace("AAAAKEY1", "AAAAOTHER"))
    refused(multi, visit(place()), "host key of the image in slot 1 is not in known_hosts")


def test_an_image_without_a_host_key(multi, place):
    (multi.root / "boot/linuxrootfs1/etc/dropbear/dropbear_rsa_host_key").unlink()
    refused(multi, visit(place()), "has no host key yet")


def test_an_image_that_does_not_let_us_in(multi, place):
    (multi.root / "boot/linuxrootfs1/etc/dropbear/authorized_keys").unlink()
    refused(multi, visit(place()), "does not accept the login key")


def test_a_receiver_that_may_not_remove_the_file(multi, place):
    (multi.root / "boot/STARTUP.cpio.gz").unlink()
    refused(multi, visit(place()), "not known whether this receiver removes STARTUP_ONCE")


def test_a_start_of_somebody_else_is_waiting(multi, place):
    multi.receiver.file("boot/STARTUP_ONCE", "something\n")
    refused(multi, visit(place()), "there is a STARTUP_ONCE already")


def test_another_image_than_asked(multi, place):
    refused(multi, visit(place(), needs("multiboot.image=third")), "slot 1 has other 1.0")


def test_a_new_kernel(multi, place):
    strict = {"allow_new_kernel": False}
    refused(multi, visit(place(settings=strict)), "the kernel of slot 1 never started here")


def test_a_kernel_that_started_before(multi, place):
    round = visit(place())
    round.start()
    round.finish()

    round = visit(place(settings={"allow_new_kernel": False}))
    round.start()
    round.finish()
    assert clean(multi)


def test_a_recording(multi, place):
    multi.receiver.record()
    refused(multi, visit(place()), "a recording is running")


def test_software_that_is_being_installed(multi, place, monkeypatch):
    # The health check finds this too; here it starts just after that.
    monkeypatch.setattr(power, "writing", lambda ssh: ["opkg is running", "sda is written to"])
    refused(multi, visit(place()), "busy: test-receiver: opkg is running$")


@pytest.mark.parametrize("role", ["in-use", None])
def test_only_a_free_receiver(multi, place, role):
    refused(multi, visit(place(role=role) if role else place(role="in-use")), "role: free")


def test_forbidden(multi, place):
    refused(multi, visit(place(forbidden=["reboot"])), "forbids reboot")


def test_a_lock_that_the_other_images_cannot_see(multi, place):
    refused(multi, visit(place(settings={"single_image": True})), "seen from every image")


def test_a_missing_token_does_not_stop_other_tests(place):
    settings = {"power_token": {"secret": "NOT_THERE"}}
    assert place(settings=settings).missing == []
    with pytest.raises(ConfigError, match="secret"):
        place(settings={"power_token": "literal"})


def test_the_lock_stays_ours_during_the_restart(multi, place):
    round = visit(place())
    round.start()
    try:
        assert "owner=alice" in (multi.root / LOCK).read_text()
        assert threading.active_count() > 1  # it is still extended
    finally:
        round.finish()


@pytest.mark.usefixtures("same_startup")
def test_a_disruptive_test_may_use_the_web_interface(multi, place):
    """It runs in a test image, and what it changes there is nobody's."""
    round = visit(place(), DISRUPTIVE)
    round.start()
    round.place.check_change("this")
    (multi.root / "home/root/new").write_text("x")
    round.finish()

    assert not [remark for remark in round.remarks if "safe test" in remark]
