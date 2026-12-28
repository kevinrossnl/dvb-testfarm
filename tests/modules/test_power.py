# SPDX-License-Identifier: GPL-2.0-or-later
"""The plug, and what keeps it from damaging the storage of a receiver."""

import json
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from dvb_testfarm.config import Device
from dvb_testfarm.connect.ssh import NoConnection
from dvb_testfarm.modules import power
from dvb_testfarm.modules.power import HomeAssistant, Plug, Power, PowerRefused, plug_of, writing
from dvb_testfarm.outcome import NoResult
from dvb_testfarm.secrets import HIDDEN, Secret

BUSY = "before sda 700 0\nafter sda 900 0\n"


class Fake(Plug):
    """A plug that is only a list. `events` also has what happened around it."""

    def __init__(self, events=None, watts=None):
        self.events = [] if events is None else events
        self.measures = watts is not None
        self.values = list(watts or ())

    def switch(self, on):
        self.events.append("on" if on else "off")

    def is_on(self):
        return self.events[-1:] != ["off"]

    def watts(self, since=0):
        return self.values.pop(0) if len(self.values) > 1 else self.values[0]


class Answers:
    """The connection: `writes` has the answers on what is written, the last one stays."""

    def __init__(self, *writes, events=None, silent=False, repeat=None):
        self.writes, self.silent, self.repeat = list(writes) or [""], silent, repeat
        self.events = [] if events is None else events

    def ask(self, script, timeout=30):
        if self.silent:
            raise NoConnection("test-receiver: no answer", started=False, repeat=self.repeat)
        if script == "true":
            return ""
        self.events.append("look")
        return self.writes.pop(0) if len(self.writes) > 1 else self.writes[0]


@pytest.fixture(autouse=True)
def soon(monkeypatch):
    for name, value in {
        "PAUSE": 0,
        "OFF_SECONDS": 0,
        "QUIET_LIMIT": 0.05,
        "LOST_LIMIT": 0.05,
    }.items():
        monkeypatch.setattr(power, name, value)


def make(*writes, plug=None, **more):
    events = []
    plug = plug or Fake(events)
    guard = Power(
        plug,
        Answers(*writes, events=events, **more),
        save_logs=lambda: events.append("logs"),
        allowed=lambda: None,
    )
    return guard, events


# While something is written


def test_the_logs_come_first():
    guard, events = make()
    guard.cycle()

    assert events == ["look", "logs", "look", "off", "on"]


def test_off_takes_a_while(monkeypatch):
    """Or what is in the receiver keeps it running."""
    guard, events = make()
    monkeypatch.setattr(power, "OFF_SECONDS", 7)
    monkeypatch.setattr(power.time, "sleep", events.append)
    guard.cycle()

    assert events == ["look", "logs", "look", "off", 7, "on"]


@pytest.mark.parametrize(
    "busy, why",
    [
        (BUSY, "sda is written to"),
        ("before sda 700 0\nafter sda 700 1\n", "sda is written to"),
        ("program ofgwrite\n", "ofgwrite is running"),
        ("after sdb 5 0\n", "sdb is written to"),  # a disk that appeared
    ],
)
@pytest.mark.parametrize("lost", [False, True])
def test_refused_while_it_writes(busy, why, lost):
    guard, events = make(busy)

    with pytest.raises(PowerRefused, match=why):
        guard.cycle(lost=lost)

    assert "off" not in events and "on" not in events


def test_it_waits_until_the_writing_ends():
    guard, events = make(BUSY, BUSY, "")
    guard.off()

    assert events == ["look", "look", "look", "logs", "look", "off"]


def test_it_starts_to_write_while_the_logs_are_fetched():
    guard, events = make("", BUSY)

    with pytest.raises(PowerRefused):
        guard.off()
    assert "off" not in events


def test_a_receiver_that_does_not_answer():
    guard, events = make(silent=True)

    with pytest.raises(PowerRefused, match="nobody knows whether it is writing"):
        guard.off()
    assert events == []
    guard.cycle(lost=True)
    assert events == ["off", "on"]


def test_a_receiver_that_does_not_let_us_in_is_not_lost():
    guard, events = make(silent=True, repeat=False)

    with pytest.raises(PowerRefused, match="not possible to see what it writes"):
        guard.off(lost=True)
    assert events == []


def test_the_power_comes_back_when_the_plug_is_not_sure():
    class Unsure(Fake):
        def switch(self, on):
            super().switch(on)
            if not on:
                raise NoResult("connection", "the plug did not go off")

    plug = Unsure()
    with pytest.raises(NoResult):
        make(plug=plug)[0].cycle()
    assert plug.events == ["off", "on"]


class Failing(Fake):
    """The first times that it has to go on, it does not."""

    def __init__(self, *errors):
        super().__init__()
        self.errors = list(errors)

    def switch(self, on):
        if on and self.errors:
            self.events.append("no answer")
            raise self.errors.pop(0)
        super().switch(on)


def test_a_plug_that_does_not_answer_when_it_must_go_on():
    plug = Failing(NoResult("connection", "no answer"))
    make(plug=plug)[0].cycle()
    assert plug.events == ["off", "no answer", "on"]


def test_ctrl_c_does_not_keep_the_power_off():
    plug = Failing(KeyboardInterrupt(), KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        make(plug=plug)[0].cycle()
    assert plug.events[-1] == "on"


def test_power_that_stays_off_is_told(monkeypatch):
    monkeypatch.setattr(power, "BACK_LIMIT", 0)
    plug = Failing(NoResult("connection", "no answer"))
    with pytest.raises(NoResult, match="may still be off: no answer") as caught:
        make(plug=plug)[0].cycle()
    assert caught.value.reason == "not restored"


def test_a_plug_that_breaks_when_it_must_go_on():
    """A plug of somebody else can raise anything. The receiver still needs its power."""
    plug = Failing(OSError("cable"), ValueError("not an answer"))
    make(plug=plug)[0].cycle()
    assert plug.events == ["off", "no answer", "no answer", "on"]


def test_a_plug_that_stays_broken(monkeypatch):
    monkeypatch.setattr(power, "BACK_LIMIT", 0)
    with pytest.raises(NoResult, match="may still be off: OSError;") as caught:
        make(plug=Failing(OSError("plug.example.com: no route")))[0].cycle()
    assert caught.value.reason == "not restored"


def test_forbidden():
    def allowed():
        raise PermissionError("forbids power")

    plug = Fake()
    guard = Power(plug, Answers(), allowed=allowed)
    for switch in (guard.off, guard.on, guard.cycle):
        with pytest.raises(PermissionError):
            switch()
    assert plug.events == []


@pytest.mark.usefixtures("fast")
def test_what_the_receiver_itself_says(multi, ssh):
    assert writing(ssh) == []  # the loop device does not count

    multi.receiver.file("proc/77/comm", "ofgwrite_bin\n")
    multi.receiver.file("proc/78/comm", "sh\n")
    assert writing(ssh) == ["ofgwrite_bin is running"]


@pytest.mark.usefixtures("fast")
def test_programs_that_write(multi, ssh):
    """Of flash memory without a disk this is all that can be seen."""
    names = [
        *("opkg", "dpkg", "nandwrite", "flash_eraseall", "flashcp", "ubiformat", "ubiupdatevol"),
        *("mkfs.ext4", "mke2fs", "fsck.ext4", "e2fsck", "resize2fs", "dd", "tar", "unzip"),
    ]
    for number, name in enumerate(names, 700):
        multi.receiver.file(f"proc/{number}/comm", f"{name}\n")

    assert writing(ssh) == sorted(f"{name} is running" for name in names)


@pytest.mark.usefixtures("fast")
def test_a_disk_that_is_written_to(multi, ssh):
    stats = (multi.root / "proc/diskstats").read_text()
    # What `sync` starts is still being written while the script waits between its two looks.
    multi.receiver.program("sync", f'touch "{multi.home}/synced"')
    multi.receiver.program(
        "sleep",
        f'[ ! -e "{multi.home}/synced" ] || '
        f'{{ sed "s/ 700 / 701 /" <"{multi.root}/proc/diskstats" >"{multi.home}/new"; '
        f'cat "{multi.home}/new" >"{multi.root}/proc/diskstats"; }}',
    )
    assert " 700 " in stats
    assert writing(ssh) == ["sda is written to"]


# Deep standby


def test_deep_standby():
    assert make(plug=Fake(watts=[12.0, 5.0, 0.4]))[0].deep_standby() == 0.4


def test_not_in_deep_standby():
    with pytest.raises(AssertionError, match="still uses 12 W"):
        make(plug=Fake(watts=[12.0]))[0].deep_standby(timeout=0.01)


def test_a_plug_that_does_not_measure():
    with pytest.raises(NoResult, match="deep standby cannot be proven") as caught:
        make(plug=Fake())[0].deep_standby()
    assert not caught.value.repeat


def test_a_measurement_from_before():
    class Old(Fake):
        def watts(self, since=0):
            return None

    with pytest.raises(NoResult, match="cannot be proven: the plug gave no new measurement"):
        make(plug=Old(watts=[0]))[0].deep_standby(timeout=0.01)


# Measure


def test_the_power_that_is_used():
    guard, events = make(plug=Fake(watts=[11.5]))
    assert guard.watts() == 11.5
    assert events == []  # measuring changes nothing, so it needs no look at the disks


def test_it_waits_for_a_new_measurement():
    """An older one can be from before the receiver was switched."""

    class Slow(Fake):
        asked = []

        def watts(self, since=0):
            self.asked.append(since)
            return None if len(self.asked) < 3 else 7.0

    before = time.time()
    assert make(plug=Slow(watts=[0]))[0].watts() == 7.0
    assert len(Slow.asked) == 3 and min(Slow.asked) >= before


def test_no_new_measurement():
    class Old(Fake):
        def watts(self, since=0):
            return None

    with pytest.raises(NoResult, match="the plug gave no new measurement"):
        make(plug=Old(watts=[0]))[0].watts(timeout=0.01)


def test_no_measurement_at_all():
    with pytest.raises(NoResult, match="the plug does not measure power") as caught:
        make(plug=Fake())[0].watts()
    assert not caught.value.repeat


def test_it_is_in_the_outcome(farm):
    farm.device("desk")
    farm.run(
        """
from dvb_testfarm.modules.power import Plug, Power

pytest_plugins = ["dvb_testfarm.modules.power"]

class Simple(Plug):
    def switch(self, on): pass
    def is_on(self): return True

def test_it(dut):
    Power(Simple(), None).deep_standby()
"""
    )
    case = farm.cases["it"]
    assert case.outcome == "no result"
    assert "deep standby cannot be proven: the plug does not measure power" in case.reason


# The fixture

MODULE = 'pytest_plugins = ["dvb_testfarm.modules.power"]\n'


def test_skipped_without_a_plug(farm):
    farm.device("desk")
    farm.run(MODULE + "def test_it(dut, power): pass")

    assert farm.cases["it"].tags == ["skipped"]
    assert "no plug is connected" in farm.cases["it"].message


def test_off_by_default(farm):
    farm.device("desk")
    result = farm.run("def test_it(dut, power): pass")
    result.stdout.fnmatch_lines(["*fixture 'power' not found*"])


def test_the_fixture_asks_the_device(farm):
    farm.device("desk")
    farm.run(
        MODULE
        + """
from dvb_testfarm.modules.power import Plug

class Printed(Plug):
    def switch(self, on): open("switched.txt", "w")
    def is_on(self): return True

class Ssh:
    def ask(self, script, timeout=30): return ""

@pytest.fixture
def power_plug(dut):
    dut.ssh = Ssh()
    return Printed()

def test_it(power):
    power.cycle()
"""
    )
    assert farm.cases["it"].outcome == "failed"
    assert "impact: disruptive" in farm.cases["it"].message
    assert not (farm.pytester.path / "switched.txt").exists()


def test_never_left_without_power(farm):
    farm.device("desk", impact="disruptive", role="free")
    farm.run(
        MODULE
        + """
from dvb_testfarm.modules import power as module
from dvb_testfarm.modules.power import Plug

class Printed(Plug):
    def switch(self, on): print("plug", on)
    def is_on(self): return True
    def close(self): print("plug closed")

class Ssh:
    def ask(self, script, timeout=30): return ""

@pytest.fixture
def power_plug(dut):
    dut.ssh = Ssh()
    return Printed()

def test_it(power):
    power.off()
    assert False
"""
    )
    assert farm.cases["it"].outcome == "failed"
    out = farm.pytester.runpytest_subprocess("-rA").stdout.str()
    assert out.index("plug False") < out.index("plug True") < out.index("plug closed")


def test_never_left_without_power_when_on_failed(farm):
    farm.device("desk", impact="disruptive", role="free")
    farm.run(
        MODULE
        + """
from dvb_testfarm.modules import power as module
from dvb_testfarm.modules.power import Plug
from dvb_testfarm.outcome import NoResult

module.PAUSE = 0

class Printed(Plug):
    failed = False
    def switch(self, on):
        if on and not self.failed:
            self.failed = True
            raise NoResult("connection", "Home Assistant: no answer")
        with open("switched.txt", "a") as file:
            file.write(f"{on} ")
    def is_on(self): return True

class Ssh:
    def ask(self, script, timeout=30): return ""

@pytest.fixture
def power_plug(dut):
    dut.ssh = Ssh()
    return Printed()

def test_it(power):
    power.off()
    power.on()
"""
    )
    assert farm.cases["it"].outcome == "no result"
    # Twice: a test without a result is repeated.
    assert (farm.pytester.path / "switched.txt").read_text() == "False True " * 2


# Home Assistant

TOKEN = "hunter2token"


@pytest.fixture
def home():
    """Answers as Home Assistant does. `requests` has what it was asked."""

    class Handler(BaseHTTPRequestHandler):
        def answer(self, code, body=None, **headers):
            self.send_response(code)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def handle_it(self):
            size = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(size)) if size else None
            server.requests.append((self.command, self.path, data))
            if self.headers["Authorization"] != f"Bearer {TOKEN}":
                return self.answer(401)
            if server.elsewhere:
                return self.answer(302, Location=server.elsewhere)
            if self.command == "POST":
                if not server.stuck:
                    state = "on" if self.path.endswith("turn_on") else "off"
                    server.states[data["entity_id"]]["state"] = state
                return self.answer(200, [])
            found = server.states.get(self.path.removeprefix("/api/states/"))
            return self.answer(200 if found else 404, found)

        do_GET = do_POST = handle_it

        def log_message(self, *arguments):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.requests, server.elsewhere, server.stuck = [], None, False
    server.states = {
        "switch.plug": {"state": "on"},
        "sensor.plug_power": {
            "state": "11.5",
            "last_updated": "2026-01-01T10:00:00+00:00",
            "last_reported": "2026-01-01T10:05:00+00:00",
            "attributes": {"unit_of_measurement": "W"},
        },
    }
    server.url = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def plug(home, token=TOKEN, sensor="sensor.plug_power", switch="switch.plug"):
    return HomeAssistant(home.url + "/", switch, Secret("PLUG_TOKEN", token), sensor)


def test_switch(home):
    one = plug(home)
    assert one.is_on()
    one.switch(False)
    assert not one.is_on()
    one.switch(True)

    posts = [request for request in home.requests if request[0] == "POST"]
    assert posts == [
        ("POST", "/api/services/switch/turn_off", {"entity_id": "switch.plug"}),
        ("POST", "/api/services/switch/turn_on", {"entity_id": "switch.plug"}),
    ]


def test_a_plug_that_does_not_move(home, monkeypatch):
    monkeypatch.setattr(power, "PLUG_LIMIT", 0.01)
    home.stuck = True
    with pytest.raises(NoResult, match="the plug did not go off"):
        plug(home).switch(False)


def test_measure(home):
    moment = datetime(2026, 1, 1, 10, 4, tzinfo=UTC).timestamp()
    one = plug(home)

    assert one.measures
    assert one.watts() == one.watts(since=moment) == 11.5
    assert one.watts(since=moment + 120) is None  # from before
    home.states["sensor.plug_power"]["attributes"]["unit_of_measurement"] = "kW"
    assert one.watts() == 11500
    home.states["sensor.plug_power"]["attributes"]["unit_of_measurement"] = "kWh"
    with pytest.raises(NoResult, match="does not measure power"):
        one.watts()


def test_without_a_sensor(home):
    one = plug(home, sensor=None)
    assert not one.measures and one.watts() is None


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
def test_a_plug_that_is_lost(home, state):
    home.states["switch.plug"]["state"] = state
    with pytest.raises(NoResult, match="does not know how switch.plug is now"):
        plug(home).is_on()


def test_errors_without_the_token_or_the_address(home):
    cases = [
        (plug(home, token="hunter2wrong"), "it refuses the token"),
        (plug(home, switch="switch.other"), "it does not know that name"),
    ]
    for one, why in cases:
        with pytest.raises(NoResult, match=why) as caught:
            one.is_on()
        assert "hunter2" not in str(caught.value) and "127.0.0.1" not in str(caught.value)
        assert "hunter2" not in repr(one)
    assert HIDDEN.clean("Bearer hunter2wrong") == "Bearer ***"


def test_the_token_does_not_go_to_a_proxy(home, monkeypatch):
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.delenv("no_proxy", raising=False)
    assert plug(home).is_on()


def test_the_token_does_not_travel(home):
    home.elsewhere = home.url + "/api/states/switch.plug"
    with pytest.raises(NoResult, match="it answers 302"):
        plug(home).is_on()
    assert len(home.requests) == 1


def test_nobody_answers():
    one = HomeAssistant("http://127.0.0.1:9", "switch.plug", Secret("PLUG_TOKEN", TOKEN))
    with pytest.raises(NoResult, match="Home Assistant: no answer") as caught:
        one.is_on()
    assert "127.0.0.1" not in str(caught.value)


@pytest.mark.parametrize(
    "url, switch",
    [
        ("example.com", "switch.plug"),
        ("https://me:word@example.com", "switch.plug"),
        ("https://example.com/x?y", "switch.plug"),
        ("https://example.com", "light.plug"),
        ("https://example.com", "switch.plug/../x"),
    ],
)
def test_settings_that_cannot_be_right(url, switch):
    with pytest.raises(ValueError):
        HomeAssistant(url, switch, Secret("PLUG_TOKEN", TOKEN))


def test_the_settings_of_a_device():
    def device(**settings):
        return Device("test-receiver", "multiboot-receiver", settings=settings)

    url, name = "https://example.com", "switch.plug"
    token = Secret("PLUG_TOKEN", TOKEN)
    assert plug_of(device()) is None
    found = plug_of(device(power_url=url, power_switch=name, power_token=token))
    assert isinstance(found, HomeAssistant) and not found.measures
    with pytest.raises(NoResult, match="settings.power_switch: is missing"):
        plug_of(device(power_url=url, power_token=token))
    with pytest.raises(NoResult, match="the secret PLUG_TOKEN has no value"):
        plug_of(device(power_url=url, power_switch=name, power_token=Secret("PLUG_TOKEN")))
    with pytest.raises(NoResult, match="must start with `switch.`"):
        plug_of(device(power_url=url, power_switch="light.x", power_token=token))
