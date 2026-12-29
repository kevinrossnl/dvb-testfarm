# SPDX-License-Identifier: GPL-2.0-or-later
"""A UPS that is pretended: what it says, and what a test does then."""

import json
import socketserver
import threading
import time

import pytest

from dvb_testfarm import supply
from dvb_testfarm.outcome import NoResult, Reason
from dvb_testfarm.supply import BATTERY, MAINS, UNKNOWN, File, Nut, State, Watch, load, main, write


class Ups(socketserver.ThreadingTCPServer):
    """Answers as NUT does. `whole` False: the connection breaks halfway."""

    daemon_threads = True

    def __init__(self):
        self.values = {"ups.status": "OL CHRG", "battery.charge": "94", "battery.runtime": "3650"}
        self.error, self.whole = None, True
        super().__init__(("127.0.0.1", 0), self.Answer)

    class Answer(socketserver.StreamRequestHandler):
        def handle(self):
            ups = self.server
            asked = self.rfile.readline().decode().strip()
            assert asked == "LIST VAR ups"
            if ups.error:
                self.wfile.write(f"ERR {ups.error}\n".encode())
                return
            lines = [f'VAR ups {name} "{value}"' for name, value in ups.values.items()]
            text = "\n".join(["BEGIN LIST VAR ups", 'VAR ups ups.mfr "Some \\"one\\""', *lines])
            self.wfile.write((text + ("\nEND LIST VAR ups\n" if ups.whole else "")).encode())


@pytest.fixture
def ups():
    with Ups() as server:
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        yield server
        server.shutdown()


@pytest.fixture
def nut(ups):
    return Nut("127.0.0.1", port=ups.server_address[1])


# What it says


@pytest.mark.parametrize(
    ("status", "kind"),
    [("OL", MAINS), ("OL CHRG", MAINS), ("OL LB", MAINS), ("OB DISCHRG", BATTERY), ("", UNKNOWN)],
)
def test_the_status(ups, nut, status, kind):
    ups.values["ups.status"] = status
    assert nut.read().kind == kind


def test_the_numbers(ups, nut):
    assert nut.read() == State(MAINS, 94, 3650)
    del ups.values["battery.runtime"]
    ups.values["battery.charge"] = "nan"
    assert nut.read() == State(MAINS)


@pytest.mark.parametrize("status", ["OB LB", "FSD OL"])
def test_nearly_empty_goes_before_the_numbers(ups, nut, status):
    ups.values["ups.status"] = status
    assert nut.read() == State(BATTERY, 94, 0)


def test_what_is_wrong_is_unknown_and_no_power_cut(ups, nut):
    ups.whole = False
    assert nut.read().kind == UNKNOWN
    ups.error = "DATA-STALE"
    assert nut.read() == State(UNKNOWN, why="the UPS says ERR DATA-STALE")
    ups.shutdown()
    ups.server_close()
    state = nut.read()
    assert state.kind == UNKNOWN and "127.0.0.1" not in str(state)


def test_a_ups_that_says_nothing(ups, nut, monkeypatch):
    monkeypatch.setattr(supply, "ANSWER", 0.2)
    monkeypatch.setattr(Ups.Answer, "handle", lambda self: time.sleep(1))
    assert nut.read().kind == UNKNOWN


def test_a_file(tmp_path):
    path = tmp_path / "kept/supply.json"
    assert File(path).read().kind == UNKNOWN
    for state in (State(MAINS, 94, 3650), State(BATTERY, 80, since=5.0)):
        write(path, state)
        assert File(path).read() == state
    data = json.loads(path.read_text())
    for wrong in ({**data, "seen": time.time() - 61}, {**data, "more": 1}, [], {}):
        path.write_text(json.dumps(wrong))
        assert File(path).read().kind == UNKNOWN


# When the tests stop


def described(**more):
    return supply.parse({"file": "x", "lasts_minutes": 12, "keep_minutes": 5, **more})


@pytest.mark.parametrize(
    ("state", "stops"),
    [
        (State(MAINS, 1, 1), False),
        (State(UNKNOWN), False),
        (State(BATTERY, 100, 3000, since=941), False),  # a short dip
        (State(BATTERY, 100, 3000, since=940), True),
        (State(BATTERY, 100, 300, since=999), True),  # the UPS says 5 minutes
        (State(BATTERY, 41, 3000, since=999), True),  # 41% of 12 minutes
        (State(BATTERY, 43, 3000, since=999), False),
        (State(BATTERY), False),
    ],
)
def test_when_the_tests_stop(state, stops):
    assert described().must_stop(state, now=1000) is stops


def test_the_time_that_passed_counts():
    patient = described(stop_after_seconds=420)
    assert not patient.must_stop(State(BATTERY, since=581), now=1000)
    assert patient.must_stop(State(BATTERY, since=580), now=1000)
    assert patient.left(State(BATTERY, since=440), now=1000) == 160
    assert patient.left(State(BATTERY, since=0), now=1000) == 0


class Says:
    """A source that says these things, one after another; the last one stays."""

    def __init__(self, *states):
        self.states = list(states)

    def read(self):
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = 1000.0

        def time(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds

    clock = Clock()
    monkeypatch.setattr(supply, "time", clock)
    return clock


def watch(*states, **more):
    return Watch(supply.Supply(Says(*states), lasts=720, needs=300, **more))


def test_a_test_waits_for_the_end_of_a_short_dip(clock):
    watch(State(BATTERY), State(BATTERY), State(MAINS)).wait()
    assert clock.now == 1004


def test_a_test_does_not_begin_during_a_power_cut(clock):
    with pytest.raises(NoResult, match="there is a power cut") as error:
        watch(State(BATTERY)).wait()
    assert clock.now == 1060
    assert error.value.reason == Reason.POWER and error.value.repeat is False


def test_every_power_cut_has_its_own_time(clock):
    found = watch(State(BATTERY), State(MAINS), State(BATTERY))
    assert found.look().since == 1000
    found.look()
    clock.sleep(100)
    assert found.look().since == 1100


def test_a_disruptive_test_needs_mains_and_charge():
    watch(State(MAINS, 50)).wait(disruptive=True)
    for state, why in (
        (State(MAINS, 49), "50%, and it is 49%"),
        (State(MAINS), "it is unknown"),
        (State(UNKNOWN, why="no answer"), "no answer"),
    ):
        watch(state).wait()  # any other test goes on
        with pytest.raises(NoResult, match=why):
            watch(state).wait(disruptive=True)


# supply.yaml


def test_the_file_of_the_docs(tmp_path):
    page = (supply.Path(__file__).parents[2] / "docs/power-cut.md").read_text(encoding="utf-8")
    path = tmp_path / "supply.yaml"
    path.write_text(page.split("```yaml\n")[1].split("```")[0])
    found = load(path)
    assert (found.lasts, found.stop_after, found.needs, found.charge) == (720, 60, 300, 50)
    assert (found.source.address, found.source.name) == ("ups.example.com", "ups")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("lasts_minutes: 5", "needs `nut` or `file`"),
        ("{file: x, nut: {address: a}, lasts_minutes: 5}", "needs `nut` or `file`"),
        ("file: x", "lasts_minutes: is missing"),
        ("{file: x, lasts_minutes: 5, keep_minutes: 5}", "is less than"),
        ("{file: x, lasts_minutes: 0}", "above 0"),
        ("{file: x, lasts_minutes: .nan}", "above 0"),
        ("{file: x, lasts_minutes: true}", "above 0"),
        ("{file: x, lasts_minutes: 5, minutes: 5}", "unknown field"),
        ("{nut: {address: 'me:secret@ups'}, lasts_minutes: 5}", "holds a login"),
        ("{", "not valid YAML"),
    ],
)
def test_mistakes(tmp_path, capsys, text, message):
    path = tmp_path / "supply.yaml"
    path.write_text(text)
    assert main([str(path)]) == 2
    said = capsys.readouterr().err
    assert message in said and "supply.yaml" in said and "devices.yaml" not in said


def test_the_command(tmp_path, ups, capsys):
    path = tmp_path / "supply.yaml"
    path.write_text(
        f"{{nut: {{address: 127.0.0.1, port: {ups.server_address[1]}}}, lasts_minutes: 5}}"
    )
    assert main([str(path)]) == 0
    assert capsys.readouterr().out == "mains, battery 94%, about 61 minutes left\n"
    ups.values["ups.status"] = "OB"
    assert main([str(path)]) == 75


# In pytest


def test_no_test_begins_without_power(farm):
    farm.device("desk")
    kept = farm.path / "supply.json"
    (farm.path / "supply.yaml").write_text(f"{{file: {kept}, lasts_minutes: 5}}")
    write(kept, State(BATTERY, since=time.time() - 90))
    farm.run("def test_it(dut): pass", "--dut-supply=supply.yaml")
    assert "no result: power: there is a power cut" in farm.cases["it"].message
    assert "desk prepare" not in farm.journal

    write(kept, State(MAINS))
    farm.run("def test_it(dut): pass", "--dut-supply=supply.yaml")
    assert farm.cases["it"].tags == []


def test_a_mistake_shows_before_the_first_test(farm):
    farm.device("desk")
    result = farm.run("def test_it(dut): pass", "--dut-supply=nowhere.yaml")
    assert "nowhere.yaml: cannot be read" in str(result.stderr) + str(result.stdout)
    assert "desk prepare" not in farm.journal
