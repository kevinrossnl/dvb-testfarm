# SPDX-License-Identifier: GPL-2.0-or-later
"""A test measures time; before, after, the difference and the spread are in the report."""

import subprocess
from pathlib import Path

import pytest

from dvb_testfarm.perf import Seconds, Timing, on_device
from dvb_testfarm.places.base import ForbiddenAction, Result
from dvb_testfarm.report import evidence

ROOT = Path(__file__).resolve().parents[2]


def answers(*values):
    """An action that takes these times, one by one."""
    values = list(values)
    return lambda: Seconds(values.pop(0))


@pytest.fixture
def kept(monkeypatch):
    recorder = evidence.Recorder()
    monkeypatch.setattr(evidence, "RECORDER", recorder)
    recorder.begin()
    return recorder.found


def test_the_measurement_goes_to_the_report(kept):
    timing = Timing("open the menu")
    timing.before(answers(9, 0.5, 0.6, 0.4), runs=3)
    assert kept == []
    timing.after(answers(9, 0.2, 0.1, 0.3), runs=3)

    assert kept == [
        {
            "is": "measurement",
            "name": "open the menu",
            "before": [0.5, 0.6, 0.4],  # the first run, of 9 seconds, does not count
            "after": [0.2, 0.1, 0.3],
            "unit": "s",
        }
    ]
    assert timing.change == pytest.approx(-0.6)


def test_it_uses_a_clock_for_an_ordinary_action(monkeypatch):
    moments = iter([10, 11, 20, 22.5])
    monkeypatch.setattr("dvb_testfarm.perf.clock", lambda: next(moments))
    done = []

    timing = Timing("work")
    timing.before(lambda: done.append("run"), runs=2, warm_up=0, reset=lambda: done.append("reset"))

    assert timing.times["before"] == [1, 2.5]
    assert done == ["reset", "run", "reset", "run"]  # the reset is outside the time


@pytest.mark.parametrize(
    ("after", "fails"),
    [
        ([1.05, 1.06, 1.07], False),  # slower, but within the limit
        ([0.9, 1.5, 1.6], False),  # overlaps, so it can be chance
        ([1.4, 1.5, 1.6], True),
        ([0.4, 0.5, 0.6], False),
    ],
)
def test_check(kept, after, fails):
    timing = Timing("zap")
    timing.before(answers(1.0, 1.01, 1.02), runs=3, warm_up=0)
    timing.after(answers(*after), runs=3, warm_up=0)

    if fails:
        with pytest.raises(AssertionError, match=r"^zap became slower: 1.01 s before, 1.5 s after"):
            timing.check(slower=0.1)
    else:
        timing.check(slower=0.1)
    assert len(kept) == 1  # also in the report when it fails


def test_one_value_is_not_enough_to_judge(kept):
    timing = Timing("zap")
    timing.before(answers(1), runs=1, warm_up=0)
    timing.after(answers(5), runs=1, warm_up=0)

    with pytest.raises(ValueError, match="at least 2 runs"):
        timing.check(slower=0.1)


def test_mistakes(kept):
    timing = Timing("zap")
    with pytest.raises(RuntimeError, match="before"):
        timing.after(answers(1))
    with pytest.raises(RuntimeError, match="before"):
        timing.check(slower=0.1)
    with pytest.raises(ValueError, match="runs"):
        timing.before(answers(1), runs=0)
    with pytest.raises(ValueError, match="slower"):
        timing.check(slower=-1)


def test_an_action_that_fails_leaves_no_half_measurement(kept):
    timing = Timing("zap")
    timing.before(answers(1, 1), runs=2, warm_up=0)
    with pytest.raises(OSError):
        timing.after(lambda: (_ for _ in ()).throw(OSError("lost")), runs=2)
    assert kept == []


class Device:
    """Runs the commands on this computer."""

    def __init__(self, forbidden=()):
        self.forbidden = forbidden

    def check_allowed(self, action):
        if action in self.forbidden:
            raise ForbiddenAction(action)

    def run(self, command, timeout=30):
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return Result(done.returncode, done.stdout, done.stderr)


def test_the_device_itself_measures():
    """So the time of the connection does not count."""
    took = on_device(Device(), ["sh", "-c", 'echo "$1"; sleep 0.3', "x", "a 'quoted' word"])

    assert isinstance(took, Seconds)
    assert 0.25 < took < 5


def test_a_command_that_fails_is_no_measurement():
    with pytest.raises(OSError, match="exit code 3: no such thing"):
        on_device(Device(), ["sh", "-c", "echo no such thing >&2; exit 3"])


def test_what_is_forbidden_stays_forbidden():
    with pytest.raises(ForbiddenAction):
        on_device(Device(["reboot"]), ["/sbin/reboot"])


ROUND = """
from dvb_testfarm.perf import Seconds, Timing

def answers(*values):
    values = list(values)
    return lambda: Seconds(values.pop(0))

def test_menu():
    timing = Timing("open the menu")
    timing.before(answers(0.5, 0.6), runs=2, warm_up=0)
    timing.after(answers(0.1, 0.2), runs=2, warm_up=0)
    timing.check(slower=0.2)

def test_zap():
    timing = Timing("zap in WORD at ADDRESS")
    timing.before(answers(1, 1.1), runs=2, warm_up=0)
    timing.after(answers(3, 3.1), runs=2, warm_up=0)
    timing.check(slower=0.2)

@pytest.mark.dut()
def test_device(dut): pass
"""


def test_a_whole_round(farm):
    word, address = "sandcastle", ".".join(["192", "168", "7", "31"])  # both invented
    farm.device("desk")
    farm.device("other", settings={}, address=address)
    farm.device(word)

    result = farm.run(
        ROUND.replace("WORD", word).replace("ADDRESS", address), "--dut-report=out", "--dut=desk"
    )

    result.assert_outcomes(passed=2, failed=1)
    page = (farm.path / "out/report.html").read_text()
    for text in ("0.55 s", "0.5 to 0.6 in 2 measurements", "0.15 s", "0.1 to 0.2 in 2 meas"):
        assert text in page
    assert "\u22120.4 s (\u221273%)" in page
    assert "zap in" in page
    for name in ("public.html", "statement.md"):
        text = (farm.path / "out" / name).read_text()
        assert word not in text
        assert address not in text
    assert "zap in *** at ***" in (farm.path / "out/public.html").read_text()


def test_the_page_explains_every_call():
    page = (ROOT / "docs/perf.md").read_text()
    for name in ("before", "after", "check", "change", "on_device", "runs", "warm_up", "reset"):
        assert f"`{name}" in page or f".{name}" in page, name
