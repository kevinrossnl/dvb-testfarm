# SPDX-License-Identifier: GPL-2.0-or-later
"""A round over several devices, with real processes of pytest."""

import os
import re
import signal
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dvb_testfarm import nightly, supply
from dvb_testfarm.nightly import FAILED, main
from dvb_testfarm.queue import NO_RESULT, Queue
from dvb_testfarm.schedule import ROUND, SCHEDULE, TOP, read_plan

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="signals")

# A test that knows its device, and leaves behind when it was busy.
NOTES = """\
import time
from pathlib import Path

def test_a(pytestconfig):
    (name,) = pytestconfig.option.dut
    begin = time.time()
    time.sleep({seconds})
    Path(name + ".txt").write_text(f"{{begin}} {{time.time()}}")
"""
# The disk of a real process cannot be patched from here.
PROGRAM = """\
import sys
from pathlib import Path
from dvb_testfarm import nightly, queue
queue.MOUNTS = Path("no-such-file")
sys.exit(nightly.main())
"""
PASSES = "def test_a(): pass\n"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(nightly, "POLL", 0.05)
    monkeypatch.setattr(nightly, "TICK", 0.02)


def times(farm, name):
    return tuple(map(float, (farm.folder / f"{name}.txt").read_text().split()))


def rows(farm, name="by-hand"):
    lines = [line for line in farm.summary(name).splitlines() if line.startswith("| ")]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines[2:]]


def outcomes(farm, name="by-hand"):
    return [row[2] for row in rows(farm, name)]


def until(true):
    limit = time.monotonic() + 30
    while not true():
        assert time.monotonic() < limit, "it did not happen"
        time.sleep(0.02)


# One command


def test_one_command_for_a_list_of_devices(farm):
    farm.plan("rounds: {}")
    farm.tests(NOTES.format(seconds=0))
    assert main(["run", "--device=alpha", "--device=beta"]) == 0
    assert times(farm, "alpha") and times(farm, "beta")
    assert outcomes(farm) == ["passed", "passed"]
    assert (farm.out / "by-hand/1/report.html").exists()
    assert (farm.out / "by-hand/2/report.html").exists()


def test_a_round_from_the_plan(farm):
    farm.plan("rounds: {small: {devices: [beta], options: [-k, test_b]}}")
    farm.tests(PASSES + "def test_b(): pass\n")
    assert main(["run", "small"]) == 0
    assert [row[2:4] for row in rows(farm, "small")] == [["passed", "1"]]


def test_options_of_whoever_starts_it_come_last(farm):
    farm.plan("rounds: {small: {devices: [beta], options: [-k, test_b]}}")
    farm.tests(PASSES + "def test_b(): assert 0\n")
    assert main(["run", "small", "--", "-k", "test_a"]) == 0


def test_without_a_plan(farm, tmp_path):
    farm.tests(PASSES)
    assert main(["run", "--device=alpha"]) == 0
    assert (tmp_path / "state/dvb-testfarm/queue/queue.json").exists()


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["run"], "a round or --device"),
        (["run", "small", "--device=alpha"], "a round or --device"),
        (["run", "large"], "there is no round large"),
        (["run", "--device=shed"], "shed is not in devices.yaml"),
        (["run", "unknown-device"], "shed is not in devices.yaml"),
        (["run", "--device=alpha", "--device=alpha"], "twice"),
        (["run", "--device=alpha", "--", "--dut=desk"], "is filled in by the round"),
    ],
)
def test_mistakes_before_anything_starts(farm, arguments, message, capsys):
    farm.plan("rounds: {small: {devices: [beta]}, unknown-device: {devices: [shed]}}")
    farm.tests(NOTES.format(seconds=0))
    try:
        code = main(arguments)
    except SystemExit as error:
        code = error.code
    assert code == 2
    assert message in capsys.readouterr().err
    assert not farm.out.exists()
    assert not farm.queue.exists()


# The order and the slots of the queue


def test_devices_that_share_nothing_do_not_wait_for_each_other(farm):
    farm.plan("rounds: {}")
    farm.tests(NOTES.format(seconds=2))
    assert main(["run", "--device=alpha", "--device=beta"]) == 0
    first, second = times(farm, "alpha"), times(farm, "beta")
    assert max(first[0], second[0]) < min(first[1], second[1])


def test_devices_that_share_a_source_go_in_the_order_of_the_list(farm):
    """Waiting for our own round is not `busy`, however long it takes."""
    farm.plan(
        "sources: {alpha: [dish], beta: [dish]}\nrounds: {a: {devices: [beta, alpha], wait: 0}}"
    )
    farm.tests(NOTES.format(seconds=0.3))
    assert main(["run", "a"]) == 0
    assert times(farm, "beta")[1] < times(farm, "alpha")[0]


def test_a_device_that_somebody_uses_does_not_stop_the_others(farm, capsys):
    farm.plan("rounds: {a: {devices: [alpha, beta], wait: 0.2}}")
    farm.tests(NOTES.format(seconds=0))
    with Queue(farm.queue).slot("alpha", name="bob"):
        assert main(["run", "a"]) == NO_RESULT
    assert outcomes(farm, "a") == ["no result: busy", "passed"]
    assert not (farm.folder / "alpha.txt").exists()
    # Who it was is for the terminal; the file can be shared.
    assert "alpha is used by bob until" in capsys.readouterr().out
    assert "bob" not in farm.summary("a")


def test_a_later_device_goes_before_one_that_waits(farm):
    farm.plan("rounds: {a: {devices: [alpha, beta], wait: 60}}")
    farm.tests(NOTES.format(seconds=0))
    slot = Queue(farm.queue).slot("alpha", name="bob")
    slot.acquire()

    def leave():
        until((farm.folder / "beta.txt").exists)
        time.sleep(0.3)
        slot.release()

    thread = threading.Thread(target=leave)
    thread.start()
    assert main(["run", "a"]) == 0
    thread.join()
    assert times(farm, "beta")[1] < times(farm, "alpha")[0]


def test_nobody_is_left_in_the_queue(farm):
    farm.plan("rounds: {a: {devices: [alpha, beta], wait: 0}}")
    farm.tests("def test_a(): assert 0\n")
    with Queue(farm.queue).slot("alpha", name="bob"):
        assert main(["run", "a"]) == FAILED
        assert [one.name for one in Queue(farm.queue).tickets()] == ["bob"]


def test_a_queue_that_cannot_be_used(farm):
    farm.plan("rounds: {a: {devices: [alpha, beta]}}")
    farm.tests(NOTES.format(seconds=0))
    farm.queue.mkdir()
    (farm.queue / "queue.json").write_text("{")
    assert main(["run", "a"]) == FAILED
    assert outcomes(farm, "a") == ["no result: error", "no result: error"]


def test_a_slot_that_was_lost(farm):
    """Somebody else may have used the receiver, so `passed` says nothing."""
    farm.plan("rounds: {}")
    farm.tests(f"import os\ndef test_a(): os.unlink({str(farm.queue / 'queue.json')!r})\n")
    assert main(["run", "--device=alpha"]) == NO_RESULT
    assert outcomes(farm) == ["no result: busy"]


# The outcome


BUSY = """
from dvb_testfarm.outcome import NoResult
def test_busy(): raise NoResult("busy", "somebody on a computer")
"""
FIXTURE = """
import pytest
from dvb_testfarm.outcome import NoResult
@pytest.fixture
def dish(): raise NoResult("busy", "somebody on a computer")
def test_busy(dish): pass
"""
SAYS_SO = "def test_a(): assert 0, 'no result: busy: it only says so'\n"


@pytest.mark.parametrize(
    ("tests", "outcome", "code"),
    [
        (PASSES + "def test_b(): assert 0\n", "failed", FAILED),
        (PASSES + BUSY, "no result: busy", NO_RESULT),
        (FIXTURE, "no result: busy", NO_RESULT),
        (SAYS_SO, "failed", FAILED),
        (BUSY + "def test_b(): assert 0\n", "failed", FAILED),
        (PASSES + BUSY.replace("busy", "unhealthy"), "no result: unhealthy", FAILED),
        ("import pytest\ndef test_a(): pytest.skip('closed')\n", "no result: nothing ran", FAILED),
        ("", "no result: nothing ran", FAILED),
        ("import no_such_module\n", "failed", FAILED),
        ("import os\ndef test_a(): os._exit(0)\n", "no result: error", FAILED),
    ],
)
def test_outcomes(farm, tests, outcome, code):
    farm.plan("rounds: {}")
    farm.tests(tests)
    assert main(["run", "--device=alpha"]) == code
    assert outcomes(farm) == [outcome]


def test_the_numbers(farm):
    farm.plan("rounds: {}")
    farm.tests(
        "import pytest\n" + PASSES + "def test_b(): assert 0\n"
        "def test_c(): pytest.skip('no')\n" + BUSY
    )
    main(["run", "--device=alpha"])
    assert rows(farm)[0][3:7] == ["1", "1", "1", "1"]


def test_options_that_pytest_refuses(farm):
    farm.plan("rounds: {}")
    farm.tests(PASSES)
    assert main(["run", "--device=alpha", "--", "--no-such-option"]) == FAILED
    assert outcomes(farm) == ["no result: error"]
    assert "--no-such-option" in (farm.out / "by-hand/1/log.txt").read_text()


def test_an_old_outcome_does_not_pass_for_a_new_one(farm):
    farm.plan("rounds: {}")
    farm.tests(PASSES)
    assert main(["run", "--device=alpha", "--device=beta"]) == 0
    assert main(["run", "--device=alpha", "--", "--no-such-option"]) == FAILED
    assert outcomes(farm) == ["no result: error"]
    assert not (farm.out / "by-hand/2").exists()


def test_the_summary_is_one_file_without_names(farm):
    farm.plan("sources: {alpha: [garden-dish]}\nrounds: {gamma: {devices: [alpha, beta, desk]}}")
    farm.tests("def test_delta(): assert 0, 'epsilon'\n")
    main(["run", "gamma"])
    text = farm.summary("gamma")
    assert [row[1] for row in rows(farm, "gamma")] == ["Vu+ Solo 4K", "receiver", "pc"]
    private = ("alpha", "beta", "desk", "garden", "gamma", "delta", "epsilon", "192.0.2")
    assert [word for word in (*private, "something-of-my-own") if word in text] == []
    assert str(farm.folder) not in text


def test_the_summary_is_there_from_the_begin(farm):
    """A round that is cut off must not look as if there never was one."""
    farm.plan("rounds: {}")
    farm.tests(
        "from pathlib import Path\n"
        "def test_a(): Path('seen').write_text(Path('out/by-hand/round.md').read_text())\n"
    )
    assert main(["run", "--device=alpha"]) == 0
    seen = (farm.folder / "seen").read_text()
    assert "| not finished |" in seen and "not finished" not in farm.summary()


def test_a_folder_of_somebody_else_is_never_emptied(farm, capsys):
    farm.plan("rounds: {tests: {devices: [alpha]}}")
    farm.tests(PASSES)
    (farm.folder / "tests").mkdir()
    (farm.folder / "tests/mine.py").touch()
    assert main(["run", "tests", "--out=."]) == 2
    assert "tests is not the outcome of a round" in capsys.readouterr().err
    assert (farm.folder / "tests/mine.py").exists()
    assert not farm.queue.exists()


# With places, as on real receivers


def test_the_places_of_devices(farm, monkeypatch):
    """The lock of a receiver decides there, also for who has a slot in the queue."""
    core = Path(__file__).resolve().parents[1] / "core"
    info = farm.folder / "site/fake_place-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: fake-place\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text("[dvb_testfarm.places]\ntv = fake_place:FakeReceiver\n")
    monkeypatch.setenv("PYTHONPATH", f"{info.parent}:{core}")
    device = "{kind: tv, role: free, impact: reversible, max_wait: 0, settings: {script: '%s'}}"
    farm.write(
        "devices.yaml",
        "enable: [tv]\ndevices:\n"
        f"  one: {device % '{}'}\n"
        f"""  two: {device % '{"prepare": "busy"}'}\n"""
        "  three: {kind: tv, role: in-use}\n",
    )
    farm.plan("rounds: {a: {devices: [one, two, three]}}")
    farm.tests(
        "import pytest\n"
        "@pytest.mark.dut('receiver', impact='reversible')\n"
        "def test_a(dut): dut.change()\n"
    )
    main(["run", "a", "--", "--dut-impact=reversible"])
    assert outcomes(farm, "a") == ["passed", "no result: busy", "no result: nothing ran"]


# Stopping


@pytest.mark.parametrize("send", [os.kill, os.killpg])
def test_stopping_lets_every_device_clean_up(farm, send):
    """Ctrl-C goes to every program of the terminal, and a runner stops only the first."""
    farm.plan("sources: {desk: [alpha]}\nrounds: {}")
    farm.tests(
        "import time\nfrom pathlib import Path\n"
        "def test_a(pytestconfig):\n"
        "    (name,) = pytestconfig.option.dut\n"
        "    Path(name + '.busy').touch()\n"
        "    try: time.sleep(60)\n"
        "    finally: time.sleep(0.5); Path(name + '.clean').touch()\n"
    )
    command = [sys.executable, "-c", PROGRAM, "run"]
    round = subprocess.Popen(
        [*command, "--device=alpha", "--device=beta", "--device=desk"],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    until(lambda: len(list(farm.folder.glob("*.busy"))) == 2)
    send(round.pid, signal.SIGINT)
    time.sleep(0.1)
    send(round.pid, signal.SIGTERM)  # a second one does not cut off the cleaning
    out, _ = round.communicate(timeout=60)
    assert round.returncode == FAILED, out
    assert len(list(farm.folder.glob("*.clean"))) == 2
    assert outcomes(farm) == ["no result: interrupted"] * 3
    assert Queue(farm.queue).tickets() == []


# By itself


SCHEDULED = """\
rounds:
  every-night:
    devices: [alpha]
    schedule: {at: "06:15", timezone: UTC, runner: receivers, enabled: true}
"""


def test_what_is_due_runs_once(farm, monkeypatch, capsys):
    farm.plan(SCHEDULED)
    farm.tests(PASSES)
    monkeypatch.setattr(nightly, "now", lambda: datetime(2027, 1, 6, 6, 20, tzinfo=UTC))
    assert main(["due", "--runner=receivers"]) == 0
    assert outcomes(farm, "every-night") == ["passed"]
    capsys.readouterr()
    assert main(["due", "--runner=receivers"]) == 0
    assert capsys.readouterr().out == "no round is due\n"


def test_nothing_is_due(farm, monkeypatch):
    farm.plan(SCHEDULED.replace("enabled: true", "enabled: false"))
    farm.tests(PASSES)
    monkeypatch.setattr(nightly, "now", lambda: datetime(2027, 1, 6, 6, 20, tzinfo=UTC))
    assert main(["due", "--runner=receivers"]) == 0
    assert not farm.out.exists()
    assert not farm.queue.exists()


def test_the_worst_of_two_rounds_is_the_exit_code(farm, monkeypatch):
    farm.plan(
        SCHEDULED
        + SCHEDULED.removeprefix("rounds:\n")
        .replace("every-night", "second")
        .replace("[alpha]", "[desk]\n    options: [-k, test_a]")
    )
    farm.tests(PASSES + "def test_b(): assert 0\n")
    monkeypatch.setattr(nightly, "now", lambda: datetime(2027, 1, 6, 6, 20, tzinfo=UTC))
    assert main(["due", "--runner=receivers"]) == FAILED
    assert outcomes(farm, "every-night") == ["failed"]
    assert outcomes(farm, "second") == ["passed"]


def test_the_list(farm, capsys):
    farm.plan(SCHEDULED + "  now-and-then: {devices: [alpha, desk]}\n")
    assert main(["list"]) == 0
    first, second = capsys.readouterr().out.splitlines()
    assert re.split(r"  +", first) == [
        *("every-night", "alpha", "06:15 UTC", "receivers", "on", 'cron: "15 6 * * *"'),
    ]
    assert re.split(r"  +", second) == ["now-and-then", "alpha,desk", "by hand"]


# The page


PAGE = Path(__file__).resolve().parents[2] / "docs/nightly.md"


def test_every_option_and_field_is_explained(capsys):
    page = PAGE.read_text(encoding="utf-8")
    for command in ("run", "due", "list"):
        with pytest.raises(SystemExit):
            main([command, "--help"])
        words = {word.strip(",[]") for word in capsys.readouterr().out.split()}
        options = {word for word in words if word.startswith("--") and len(word) > 2} - {"--help"}
        assert options
        assert [name for name in options if f"`{name}" not in page] == []
    assert [name for name in (*TOP, *ROUND, *SCHEDULE) if f"`{name}`" not in page] == []


def test_the_example_on_the_page_can_be_used(farm):
    example = re.search(r"^```yaml\n(.*?)^```$", PAGE.read_text("utf-8"), re.M | re.S)[1]
    farm.write("rounds.yaml", example)
    plan = read_plan("rounds.yaml")
    assert not any(one.schedule and one.schedule.enabled for one in plan.rounds)


# Power cuts


STEADY = """\
import time
from pathlib import Path

def test_a(pytestconfig):
    (name,) = pytestconfig.option.dut
    Path(name + ".begun").touch()
    try:
        time.sleep({seconds})
        Path(name + ".done").touch()
    finally:
        Path(name + ".clean").touch()
"""


@pytest.fixture
def ups(farm):
    """Say what the UPS of this farm says."""
    kept = farm.folder / "supply.json"
    farm.write("supply.yaml", f"{{file: {kept}, lasts_minutes: 5, stop_after_seconds: 1}}")

    def say(kind, **more):
        supply.write(kept, supply.State(kind, **more))

    say(supply.MAINS, charge=100)
    return say


def later(true, do):
    threading.Thread(target=lambda: (until(true), do()), daemon=True).start()


def test_a_short_dip_stops_nothing(farm, ups):
    farm.plan("supply: supply.yaml\nrounds: {}")
    farm.tests(STEADY.format(seconds=1.5))

    def dip():
        ups(supply.BATTERY)
        time.sleep(0.4)
        ups(supply.MAINS)

    later((farm.folder / "alpha.begun").exists, dip)
    assert main(["run", "--device=alpha"]) == 0


def test_a_power_cut_stops_a_round_and_puts_everything_back(farm, ups):
    farm.plan("supply: supply.yaml\nsources: {alpha: [dish], beta: [dish]}\nrounds: {}")
    farm.tests(STEADY.format(seconds=60))
    later((farm.folder / "alpha.begun").exists, lambda: ups(supply.BATTERY))
    assert main(["run", "--device=alpha", "--device=beta"]) == NO_RESULT
    assert outcomes(farm) == ["no result: power"] * 2
    assert (farm.folder / "alpha.clean").exists() and not (farm.folder / "alpha.done").exists()
    assert not (farm.folder / "beta.begun").exists()
    assert Queue(farm.queue).tickets() == []


@pytest.mark.parametrize("options", ["--dut-impact=disruptive", "--dut-impact, disruptive"])
def test_a_disruptive_test_is_never_cut_off(farm, ups, options):
    farm.plan(f"supply: supply.yaml\nrounds: {{flash: {{devices: [alpha], options: [{options}]}}}}")
    farm.tests(STEADY.format(seconds=3))
    later((farm.folder / "alpha.begun").exists, lambda: ups(supply.BATTERY))
    assert main(["run", "flash"]) == 0
    assert (farm.folder / "alpha.done").exists()


def test_unknown_stops_nothing(farm, ups):
    farm.plan("supply: supply.yaml\nrounds: {}")
    farm.tests(STEADY.format(seconds=1.5))
    later((farm.folder / "alpha.begun").exists, (farm.folder / "supply.json").unlink)
    assert main(["run", "--device=alpha"]) == 0


def test_a_round_waits_for_the_power(farm, ups):
    farm.plan("supply: supply.yaml\nrounds: {}")
    farm.write("supply.yaml", f"{{file: {farm.folder / 'supply.json'}, lasts_minutes: 5}}")
    farm.tests(NOTES.format(seconds=0))
    ups(supply.BATTERY)
    back = time.time() + 1
    later(lambda: time.time() > back, lambda: ups(supply.MAINS))
    assert main(["run", "--device=alpha"]) == 0
    assert times(farm, "alpha")[0] > back


def test_a_mistake_in_the_file_of_the_ups(farm, capsys):
    farm.plan("supply: supply.yaml\nrounds: {}")
    farm.write("supply.yaml", "{}")
    farm.tests(PASSES)
    assert main(["run", "--device=alpha"]) == 2
    assert "supply.yaml" in capsys.readouterr().err
    assert not farm.out.exists()
