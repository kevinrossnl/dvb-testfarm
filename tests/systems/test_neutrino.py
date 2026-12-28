# SPDX-License-Identifier: GPL-2.0-or-later
"""Whole rounds on a receiver that runs Neutrino. Neutrino itself only pretends."""

import os
import re
import shlex
import tarfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from dvb_testfarm.config import parse_config
from dvb_testfarm.connect.neutrino import NeutrinoWeb, NoAnswer
from dvb_testfarm.connect.ssh import Ssh
from dvb_testfarm.needs import Impact, Need, Needs
from dvb_testfarm.outcome import NoResult, Reason
from dvb_testfarm.places.base import Result
from dvb_testfarm.places.receiver import ReceiverPlace
from dvb_testfarm.systems import ProgramError
from dvb_testfarm.systems import neutrino as system_module
from dvb_testfarm.systems.neutrino import Neutrino

SAFE = Needs((Need.parse("system=neutrino"),), impact=Impact.SAFE)
REVERSIBLE = Needs((Need.parse("system=neutrino"),), impact=Impact.REVERSIBLE)
OF_ENIGMA2 = re.compile(r"enigma|openwebif|\binit [34]\b|@[A-Z]+@", re.IGNORECASE)
CONFIG = "var/tuxbox/config"
DOCS = (Path(__file__).resolve().parents[2] / "docs/neutrino.md").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def no_rest(request, monkeypatch):
    if "rest" not in request.node.name.split("[")[0].split("_"):
        monkeypatch.setattr(system_module, "SETTLE", 0)


def content(receiver):
    return {
        name: data for name, data in receiver.everything().items() if name.startswith("var/tuxbox/")
    }


def test_it_comes_with_dvb_testfarm(neutrino_place):
    """So nobody has to allow it with `enable`."""
    place = neutrino_place()
    assert isinstance(place, ReceiverPlace)
    assert isinstance(place.system, Neutrino)
    assert place.offered["system"] == "neutrino"


def test_a_safe_round(neutrino, neutrino_place, visit, scripts, tmp_path):
    before = content(neutrino)
    round = visit(neutrino_place(), SAFE)
    assert round.start() == {"version": "NI-2026.1-g0abcdef", "image": "NI 2026.1"}
    round.finish()

    assert round.remarks == []
    assert content(neutrino) == before
    assert neutrino.notes() == ["started"]
    (backup,) = (tmp_path / "work/test-receiver/backups").iterdir()
    with tarfile.open(backup) as archive:
        assert f"{CONFIG}/zapit/services.xml" in archive.getnames()
        assert "var/tuxbox/plugins/example.lua" in archive.getnames()
        settings = archive.extractfile(f"{CONFIG}/neutrino.conf").read()
    assert b"language=english" in settings and b"hunter2secret" not in settings
    sent = [line for script in scripts for line in script.splitlines()]
    assert [line for line in sent if OF_ENIGMA2.search(line)] == []


def test_a_reversible_round_puts_everything_back(neutrino, neutrino_place, visit, scripts):
    before = content(neutrino)
    round = visit(neutrino_place(), REVERSIBLE)
    round.start()
    dut = round.place
    dut.write(f"/{CONFIG}/satellites.xml", b"<satellites/>\n")
    dut.write(f"/{CONFIG}/new", b"new\n")
    dut.write("/var/tuxbox/plugins/example.lua", b"-- another\n")
    neutrino.file(f"{CONFIG}/zapit/services.xml", "a scan\n")
    neutrino.file("tmp/core.neutrino.77.1", "it broke\n")
    round.finish()

    assert round.remarks == []
    assert content(neutrino) == before
    assert not (neutrino.root / "tmp/core.neutrino.77.1").exists()
    assert neutrino.notes().count("started") == 2
    sent = [line for script in scripts for line in script.splitlines()]
    assert [line for line in sent if OF_ENIGMA2.search(line)] == []


# Stop and start


def test_stop_saves_and_nothing_starts_it_again(neutrino, neutrino_place, visit):
    round = visit(neutrino_place(), REVERSIBLE)
    round.start()
    round.place.stop_program()

    assert "starts=5" in (neutrino.root / CONFIG / "neutrino.conf").read_text()
    time.sleep(0.5)
    comms = [path.read_text().strip() for path in neutrino.root.glob("proc/[0-9]*/comm")]
    assert "neutrino" not in comms and "start_neutrino" not in comms
    for what in ("the script starts it again", "reboot", "poweroff", "crash, so reboot"):
        assert what not in neutrino.notes()

    round.place.start_program()
    comms = [path.read_text().strip() for path in neutrino.root.glob("proc/[0-9]*/comm")]
    assert sorted(comms) == ["init", "neutrino", "start_neutrino"]
    round.place.restart()  # now the script was started by us
    round.finish()
    assert "reboot" not in " ".join(neutrino.notes())


def test_what_is_started_does_not_belong_to_the_login(neutrino, neutrino_place, visit):
    """Whatever has the mark of a round is stopped when somebody finishes that round."""
    round = visit(neutrino_place(), REVERSIBLE)
    round.start()
    round.place.restart()
    (process,) = [
        path.parent.name
        for path in neutrino.root.glob("proc/[0-9]*/comm")
        if path.read_text() == "neutrino\n"
    ]
    assert b"DVB_TESTFARM" not in Path(f"/proc/{process}/environ").read_bytes()
    round.finish()


def test_it_does_not_want_to_stop(neutrino, neutrino_place, visit, monkeypatch):
    """Then all goes on as it was: the script that watches it as well."""
    monkeypatch.setattr(Neutrino, "stop", Neutrino.stop.replace("-lt 50", "-lt 7"))
    round = visit(neutrino_place(), REVERSIBLE)
    round.start()
    question = neutrino.home / "a question on the screen"
    question.touch()
    with pytest.raises(NoResult, match="neutrino did not end.*a question on the screen"):
        round.place.stop_program()
    question.unlink()
    states = [path.read_text().split(") ")[1][0] for path in neutrino.root.glob("proc/*/stat")]
    assert states == ["S", "S"]
    parent = neutrino.root / "proc"
    (script,) = [
        path.parent.name
        for path in parent.glob("[0-9]*/comm")
        if path.read_text() == "start_neutrino\n"
    ]
    assert ") T " not in Path(f"/proc/{script}/stat").read_text()
    round.finish()


def test_started_by_something_else(neutrino, neutrino_place, visit):
    """What that does when Neutrino ends is not known, and may be a restart of the receiver."""
    for path in neutrino.root.glob("proc/[0-9]*/cmdline"):
        path.write_text("another script")
    round = visit(neutrino_place(), REVERSIBLE)
    round.start()
    with pytest.raises(NoResult, match="not started by start_neutrino"):
        round.place.stop_program()
    assert "restart" not in neutrino.notes()
    for path in neutrino.root.glob("proc/[0-9]*/cmdline"):
        path.write_text("start_neutrino")
    round.finish()


# Standby


def test_standby(neutrino, neutrino_place, visit):
    NeutrinoWeb(Direct(neutrino)).get("/control/standby", "on")
    round = visit(neutrino_place(), REVERSIBLE)
    round.start()
    assert round.place.system.asleep(round.place) is True
    round.place.restart()
    assert round.place.system.asleep(round.place) is False
    round.finish()

    assert NeutrinoWeb(Direct(neutrino)).get("/control/standby") == "on\n"


def test_it_wakes_and_goes_back(neutrino, neutrino_place, visit):
    web = NeutrinoWeb(Direct(neutrino))
    web.get("/control/standby", "on")
    round = visit(neutrino_place(), REVERSIBLE)
    round.start()
    round.place.wake()
    assert round.place.asleep() is False
    assert web.get("/control/standby") == "off\n"
    round.finish()

    assert web.get("/control/standby") == "on\n"  # as it was found


def test_it_is_on_already(neutrino, neutrino_place, visit):
    round = visit(neutrino_place(), REVERSIBLE)
    round.start()
    round.place.wake()
    round.finish()
    assert "standby off" not in neutrino.notes()


def test_the_drivers_get_rest_before_the_next_step(neutrino, neutrino_place, visit, monkeypatch):
    rests = []
    round = visit(neutrino_place(), REVERSIBLE)
    round.start()
    with monkeypatch.context() as patch:
        patch.setattr(system_module, "time", SimpleNamespace(sleep=rests.append))
        round.place.system.wake(round.place)
        round.place.system.sleep(round.place)
    monkeypatch.setattr(system_module, "SETTLE", 0)
    round.finish()
    assert rests == [15, 15]


def test_it_was_on(neutrino, neutrino_place, visit):
    round = visit(neutrino_place(), REVERSIBLE)
    round.start()
    round.finish()
    assert "standby on" not in neutrino.notes()


def test_the_web_interface_starts_later_than_the_program(neutrino, neutrino_place, visit):
    NeutrinoWeb(Direct(neutrino)).get("/control/standby", "on")
    (neutrino.home / "late").touch()
    round = visit(neutrino_place(), REVERSIBLE)
    round.start()
    round.finish()
    assert NeutrinoWeb(Direct(neutrino)).get("/control/standby") == "on\n"


def test_standby_that_is_refused(neutrino, neutrino_place, visit):
    round = visit(neutrino_place(), SAFE)
    round.start()
    (neutrino.home / "wants a password").touch()
    system = round.place.system
    assert system.asleep(round.place) is None
    with pytest.raises(ProgramError, match="/control/standby.on"):
        system.sleep(round.place)
    with pytest.raises(ProgramError, match="/control/standby.off"):
        system.wake(round.place)
    # Those were answers, so there was nothing to wait for.
    assert neutrino.notes()[-3:] == ["standby", "standby on", "standby off"]
    (neutrino.home / "wants a password").unlink()
    round.finish()


# Whether somebody uses it


def timer(receiver, begin, end=0, kind=5, state=0, announce=0):
    receiver.file(
        f"{CONFIG}/timerd.conf",
        "IDS=1,12\nEVENT_TYPE_1=5\nALARM_TIME_1=1000\nSTOP_TIME_1=2000\nEVENT_STATE_1=3\n"
        f"EVENT_TYPE_12={kind}\nALARM_TIME_12={int(begin)}\nSTOP_TIME_12={int(end)}\n"
        f"ANNOUNCE_TIME_12={int(announce)}\nEVENT_STATE_12={state}\nEVENT_REPEAT_12=0\n",
    )


def check(place, visit):
    round = visit(place, SAFE)
    try:
        round.start()
    finally:
        round.finish()


def test_a_timer_that_starts_soon(neutrino, neutrino_place, visit):
    now = time.time()
    timer(neutrino, now + 300, now + 900)
    with pytest.raises(NoResult, match="a timer starts at") as error:
        check(neutrino_place(), visit)
    assert error.value.reason is Reason.BUSY


def test_a_timer_without_an_end(neutrino, neutrino_place, visit):
    """Such as one that changes the channel, or switches the receiver off."""
    timer(neutrino, time.time() + 300, kind=1)
    with pytest.raises(NoResult, match="a timer starts at"):
        check(neutrino_place(), visit)


def test_a_timer_says_so_before_it_starts(neutrino, neutrino_place, visit):
    """Neutrino can wake up and show a message minutes earlier."""
    now = time.time()
    timer(neutrino, now + 2100, now + 2400, announce=now + 1500)
    with pytest.raises(NoResult, match="a timer starts at"):
        check(neutrino_place(), visit)


def test_a_timer_that_runs(neutrino, neutrino_place, visit):
    now = time.time()
    timer(neutrino, now - 60, now + 900, state=2)
    with pytest.raises(NoResult, match="a timer is active"):
        check(neutrino_place(), visit)


@pytest.mark.parametrize(("later", "state"), [(4 * 3600, 0), (-3600, 0), (300, 4)])
def test_timers_that_do_not_matter(neutrino, neutrino_place, visit, later, state):
    """Far away, long ago, or removed."""
    timer(neutrino, time.time() + later, time.time() + later + 60, state=state)
    check(neutrino_place(), visit)


def test_a_recording(neutrino, neutrino_place, visit):
    (comm,) = [
        path for path in neutrino.root.glob("proc/[0-9]*/comm") if path.read_text() == "neutrino\n"
    ]
    (comm.parent / "fd").mkdir()
    (comm.parent / "fd/42").symlink_to(neutrino.root / "media/hdd/movie/a.ts")
    (comm.parent / "fdinfo").mkdir()
    (comm.parent / "fdinfo/42").write_text("pos:\t1\nflags:\t0100001\n")
    with pytest.raises(NoResult, match="a recording is running"):
        check(neutrino_place(), visit)


def test_a_stream(neutrino, neutrino_place, visit):
    neutrino.add("proc/net/tcp", "   1: 0A0200C0:7A6B 140200C0:C350 01 0\n")
    with pytest.raises(NoResult, match="it streams to another device"):
        check(neutrino_place(), visit)


def test_a_recording_that_goes_to_the_network_is_told(neutrino, neutrino_place, visit):
    folder = neutrino.root / "media/net/films"
    neutrino.add("proc/mounts", f"server:/films {folder} nfs rw 0 0\n")
    neutrino.add(f"{CONFIG}/neutrino.conf", f"network_nfs_recordingdir={folder}\n")
    round = visit(neutrino_place(), REVERSIBLE)
    round.start()
    recording = neutrino.file("media/net/films/new.ts", "x")
    later = time.time() + 5
    os.utime(recording, (later, later))
    round.finish()
    assert any("/media/net/films/new.ts" in remark for remark in round.remarks), round.remarks


# Versions and logs


def test_the_versions_of_an_image_with_the_other_file(neutrino, neutrino_place, visit):
    (neutrino.root / ".version").rename(neutrino.root / "etc/image-version")
    round = visit(neutrino_place(), SAFE)
    assert round.start() == {"version": "NI-2026.1-g0abcdef", "image": "NI 2026.1"}
    round.finish()


def test_versions_that_nobody_knows(neutrino, neutrino_place, visit):
    (neutrino.root / ".version").unlink()
    round = visit(neutrino_place(), SAFE)
    assert round.start() == {}
    round.finish()


def test_its_log(neutrino, neutrino_place, visit, capsys):
    neutrino.file("tmp/neutrino.log", "an old line\n")
    round = visit(neutrino_place(), SAFE)
    round.start()
    neutrino.add("tmp/neutrino.log", "a new line\n")
    round.finish()
    said = capsys.readouterr().out
    assert "device log /tmp/neutrino.log a new line" in said and "an old line" not in said


def test_a_change_in_a_safe_test_is_noticed(neutrino, neutrino_place, visit):
    round = visit(neutrino_place(), SAFE)
    round.start()
    neutrino.file(f"{CONFIG}/neutrino.conf", "language=deutsch\nstarts=4\nexample_password=x\n")
    neutrino.file(f"{CONFIG}/zapit/services.xml", "a scan\n")
    neutrino.file("usr/share/tuxbox/neutrino/lcdd/example", "another picture")
    with pytest.raises(NoResult) as error:
        round.finish()
    assert error.value.reason is Reason.NOT_RESTORED
    for name in (
        "setting:language",
        f"file:/{CONFIG}/zapit/services.xml",
        "installed:/usr/share/tuxbox/neutrino/lcdd/example",
    ):
        assert f"{name} (changed)" in error.value.detail


# The web interface


class Direct:
    """The part of a place that the web interface uses, without a round."""

    def __init__(self, receiver):
        keys = receiver.home.parent / "keys"
        keys.mkdir(exist_ok=True)
        (keys / "login").write_text("LOGINKEY")
        (keys / "known_hosts").write_text("192.0.2.10 ssh-ed25519 RECEIVERKEY\n")
        self.ssh = Ssh("test-receiver", "192.0.2.10", keys / "login", keys / "known_hosts")

    def run(self, command, timeout=30):
        answer = self.ssh.call(shlex.join(command), timeout)
        return Result(answer.code, answer.text, answer.stderr.decode())

    def check_change(self, what):
        pass


def test_a_question(neutrino):
    web = NeutrinoWeb(Direct(neutrino))
    assert web.get("/control/standby") == "off\n"
    assert web.get("/control/standby", "on") == "ok\n"
    assert neutrino.notes()[-1] == "standby on"


def test_arguments(neutrino):
    with pytest.raises(NoAnswer, match=r"/control/example\?a%20b&name=x%26y"):
        NeutrinoWeb(Direct(neutrino), start_limit=1).get("/control/example", "a b", name="x&y")
    assert neutrino.notes()[-1] == "example a%20b&name=x%26y"


def test_the_port_of_the_newer_web_interface(neutrino):
    old = neutrino.root / CONFIG / "nhttpd.conf"
    port = old.read_text().partition("=")[2]
    neutrino.file(f"{CONFIG}/ni-web.conf", f"port={port}")
    old.write_text("WebsiteMain.port=9\n")  # what stayed behind of the older one
    assert NeutrinoWeb(Direct(neutrino)).get("/control/standby") == "off\n"


def test_nobody_answers(neutrino):
    neutrino.file(f"{CONFIG}/nhttpd.conf", "WebsiteMain.port=9\n")
    with pytest.raises(NoAnswer, match="/control/standby"):
        NeutrinoWeb(Direct(neutrino), start_limit=0).get("/control/standby")


# The page about it


def test_every_expected_change_is_explained():
    assert [name for name, why in Neutrino.expected if f"\n| `{name}` | {why} |" not in DOCS] == []
    assert [folder for folder in Neutrino.folders if f"`{folder}`" not in DOCS] == []


def test_the_example_of_devices_yaml():
    (text,) = re.findall(r"```yaml\n(.*?)```", DOCS, re.DOTALL)
    (device,) = parse_config(yaml.safe_load(text)).devices
    assert device.system == "neutrino"


@pytest.mark.parametrize(
    ("path", "words", "arguments"),
    [
        ("/control/standby", ["on"], {}),
        ("/control/standby?on", [], {}),
        ("/control/zapto", ["1234"], {}),
        ("/control/reboot", [], {}),
        ("/control/volume", [], {"status": "mute"}),
        ("/control/../control/reboot", [], {}),
        ("/a/page", [], {}),
    ],
)
def test_the_web_interface_only_reads_in_a_safe_test(
    neutrino, neutrino_place, visit, path, words, arguments
):
    round = visit(neutrino_place(), SAFE)
    round.start()
    before = neutrino.notes()
    with pytest.raises(PermissionError, match='impact="reversible"'):
        NeutrinoWeb(round.place, start_limit=0).get(path, *words, **arguments)
    assert neutrino.notes() == before
    assert NeutrinoWeb(round.place).get("/control/standby") == "off\n"
    round.finish()


def test_the_web_interface_may_change_things_in_a_reversible_test(neutrino, neutrino_place, visit):
    round = visit(neutrino_place(), REVERSIBLE)
    round.start()
    assert NeutrinoWeb(round.place).get("/control/standby", "on") == "ok\n"
    round.finish()
