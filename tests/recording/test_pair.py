# SPDX-License-Identifier: GPL-2.0-or-later
"""A test with two receivers takes both locks, always in the same order."""

import json
import os
import subprocess
import sys

import pytest

from dvb_testfarm import pair
from dvb_testfarm.config import Device
from dvb_testfarm.needs import Impact, MarkError, Need, Needs, NoPlace, Wanted
from dvb_testfarm.places.base import Place

LOCK = "media/hdd/dvb-testfarm.lock"
FIRST, SECOND = "192.0.2.10", "192.0.2.11"

# Both rounds go on only when the other one has asked for a lock too. So if they took
# them in another order, each would have one and wait for the other.
CONFTEST = """
import os, time
from pathlib import Path

import dvb_testfarm.lock as lock
from dvb_testfarm import pair

lock.POLL = 0.1
if os.environ["KEEP_ORDER"] == "no":
    pair.order = lambda place: 0

MEETING = Path(os.environ["MEETING"])
acquire = lock.Lock.acquire

def acquire_and_wait(self, *arguments):
    (MEETING / self.owner).touch()
    result = acquire(self, *arguments)
    end = time.monotonic() + 60
    while len(list(MEETING.iterdir())) < 2:
        assert time.monotonic() < end, "the other round does not come"
        time.sleep(0.05)
    return result

lock.Lock.acquire = acquire_and_wait
"""
TEST = """
import os
import pytest

def note(text):
    with open(os.environ["JOURNAL"], "a") as journal:
        journal.write(f"{text}\\n")

@pytest.mark.dut("mine", impact="safe")
@pytest.mark.other_dut("other")
def test_both(dut, other_dut):
    note(f"begin with {dut.device.address} and {other_dut.device.address}")
    assert dut.run(["cat", "/etc/hostname"]).stdout == "hiddentv\\n"
    assert other_dut.run(["cat", "/etc/hostname"]).stdout == "hiddentv\\n"
    note("end")
"""


@pytest.fixture
def two_rounds(receivers, device, tmp_path):
    """Run the same test on two computers at once. They describe the receivers differently."""

    def run(keep_order, max_wait):
        meeting = tmp_path / "meeting"
        meeting.mkdir()
        rounds = []
        for owner, mine, other in (("alice", FIRST, SECOND), ("bob", SECOND, FIRST)):
            folder = tmp_path / owner
            folder.mkdir()
            found = {
                "a": device(mine, owner, properties={"mine": True}, max_wait=max_wait),
                "b": device(other, owner, properties={"other": True}, max_wait=max_wait),
            }
            (folder / "devices.yaml").write_text(json.dumps({"devices": found}))
            (folder / "conftest.py").write_text(CONFTEST)
            (folder / "test_it.py").write_text(TEST)
            rounds.append(
                subprocess.Popen(
                    [sys.executable, "-m", "pytest", "-q", "--rootdir=.", "--dut-repeat=0"],
                    cwd=folder,
                    env={
                        **os.environ,
                        "KEEP_ORDER": keep_order,
                        "MEETING": str(meeting),
                        "JOURNAL": str(tmp_path / "journal"),
                    },
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
            )
        outputs = [round.communicate(timeout=240)[0] for round in rounds]
        return [round.returncode for round in rounds], "\n".join(outputs)

    return run


def test_two_rounds_do_not_wait_for_each_other(two_rounds, receivers, tmp_path):
    codes, output = two_rounds("yes", max_wait=120)

    assert codes == [0, 0], output
    lines = (tmp_path / "journal").read_text().splitlines()
    assert lines[1::2] == ["end", "end"]  # one after the other
    assert sorted(lines[::2]) == [
        f"begin with {FIRST} and {SECOND}",
        f"begin with {SECOND} and {FIRST}",
    ]
    assert not any((receiver.root / LOCK).exists() for receiver in receivers.values())


def test_without_the_order_they_would(two_rounds):
    """This shows that the test above can fail."""
    codes, output = two_rounds("no", max_wait=2)

    assert 1 in codes, output
    assert "::test_both: busy: " in output


def test_second_receiver_is_busy(receivers, device, pytester):
    """The first one is free again, and the outcome says which one was busy."""
    found = {"one": device(FIRST), "two": device(SECOND, max_wait=0)}
    (pytester.path / "devices.yaml").write_text(json.dumps({"devices": found}))
    lock = receivers[SECOND].file(LOCK, "")
    lock.write_text(
        "id=ab\nowner=bob\nbegin=1\nend=4000000000\nboot=11111111-aaaa\nuptime_end=9000\n"
    )
    pytester.makepyfile(
        """
import pytest

@pytest.mark.dut("receiver", impact="safe")
def test_it(dut, other_dut): pass
"""
    )
    result = pytester.runpytest_subprocess("--dut-repeat=0", "--junitxml=junit.xml")

    result.stdout.fnmatch_lines(["*::test_it: busy: two is used by bob until*"])
    assert not (receivers[FIRST].root / LOCK).exists()
    assert "owner=bob" in lock.read_text()


def test_result_names_both(receivers, device, pytester):
    found = {"one": device(SECOND), "two": device(FIRST)}
    (pytester.path / "devices.yaml").write_text(json.dumps({"devices": found}))
    pytester.makepyfile(
        """
import pytest

@pytest.mark.dut("receiver", impact="safe")
def test_it(dut, other_dut):
    assert (dut.device.name, other_dut.device.name) == ("one", "two")
"""
    )
    pytester.runpytest_subprocess("--junitxml=junit.xml").assert_outcomes(passed=1)

    text = (pytester.path / "junit.xml").read_text()
    for name, value in (("place", "one"), ("other_place", "two"), ("other_commit", "0abcdef123")):
        assert f'name="dut.{name}" value="{value}"' in text


# The choice


class FakePlace(Place):
    prepare = health = snapshot = restore = compare = release = None

    def __init__(self, name, address=None, **properties):
        super().__init__(Device(name=name, kind="fake", address=address, properties=properties))
        self.receiver = address is not None


FakePlace.__abstractmethods__ = frozenset()


def needs(*texts):
    return Needs(must=tuple(map(Need.parse, texts)), impact=Impact.SAFE)


def chosen(first, second, *places):
    # Asking for every device by name, because a receiver that is in use is refused.
    names = tuple(place.device.name for place in places)
    wanted = Wanted(names=names, in_use_ok=names)
    found = pair.choose_all([needs(*first), needs(*second)], places, wanted, None, {})
    return [place.device.name for place in found]


def test_the_second_may_need_what_the_first_would_take():
    both, one = FakePlace("both", a=True, b=True), FakePlace("one", a=True)

    assert chosen(["a"], ["b"], both, one) == ["one", "both"]


def test_no_second_device():
    with pytest.raises(NoPlace, match="besides one, for `other_dut`: .*does not offer b"):
        chosen(["a"], ["b"], FakePlace("one", a=True, b=True), FakePlace("two", c=True))


def test_no_first_device():
    with pytest.raises(NoPlace, match="^no place fits this test"):
        chosen(["x"], ["b"], FakePlace("one", b=True), FakePlace("two", b=True))


def test_one_receiver_described_twice_is_one_receiver():
    one = FakePlace("one", address="tv.example.com", a=True)
    two = FakePlace("two", address="TV.example.com", a=True)

    with pytest.raises(NoPlace, match="for `other_dut`"):
        chosen(["a"], ["a"], one, two)


def test_order_does_not_depend_on_the_names():
    here = [FakePlace("a", "192.0.2.11"), FakePlace("b", "192.0.2.10"), FakePlace("pc")]
    there = [FakePlace("x", "192.0.2.10"), FakePlace("y", "192.0.2.11"), FakePlace("desk")]

    addresses = [
        [place.device.address for place in sorted(places, key=pair.order)]
        for places in (here, there)
    ]
    assert addresses == [["192.0.2.10", "192.0.2.11", None]] * 2


def test_mark_knows_needs_only(pytester):
    items = pytester.getitems(
        """
import pytest

@pytest.mark.other_dut("tuners", impact="safe")
def test_it(dut, other_dut): pass
"""
    )
    with pytest.raises(MarkError, match="knows only `prefer`"):
        pair.all_needs(items[0], Needs())


def test_mark_without_the_fixture(pytester):
    pytester.makepyfile("""
import pytest

@pytest.mark.other_dut("tuners")
def test_it(): pass
""")
    pytester.runpytest_subprocess().stdout.fnmatch_lines(["*the mark does nothing*"])
