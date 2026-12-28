# SPDX-License-Identifier: GPL-2.0-or-later
"""A test chooses its system. Without a choice it never runs on another one than enigma2."""

import dataclasses
from datetime import UTC, datetime

import pytest

from dvb_testfarm.needs import Impact, Need, Needs, NoPlace, Wanted, choose
from dvb_testfarm.places.base import build_places, load_kinds
from dvb_testfarm.secrets import SecretStore

NOON = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def pick(installed, config):
    (lantern,) = config().devices
    enigma2 = dataclasses.replace(lantern, name="other", system=None)
    devices = dataclasses.replace(config(), devices=(lantern, enigma2))
    places = build_places(devices, load_kinds(devices), SecretStore({}))

    def make(*texts, names=(), only=None, prefer=(), needs=()):
        asked = Needs(
            tuple(map(Need.parse, texts)), tuple(map(Need.parse, prefer)), impact=Impact.SAFE
        )
        wanted = Wanted(names=names, needs=tuple(map(Need.parse, needs)))
        there = [place for place in places if only in (None, place.device.name)]
        return choose(asked, there, wanted, NOON, {}).device.name

    return make


def test_the_test_names_its_system(pick):
    assert pick("system=lantern") == "test-receiver"
    assert pick("system=enigma2") == "other"


def test_a_test_that_names_none_gets_enigma2(pick):
    assert pick() == "other"
    assert pick("receiver") == "other"


@pytest.mark.parametrize(
    "more",
    [
        {"names": ("test-receiver",)},
        {"needs": ("system=lantern",)},
        {"prefer": ("system=lantern",)},
    ],
)
def test_nothing_else_brings_it_to_another_system(pick, more):
    with pytest.raises(NoPlace, match="runs lantern.*`system=lantern`"):
        pick("receiver", only="test-receiver", **more)


def test_a_property_of_the_system_is_not_enough(pick):
    with pytest.raises(NoPlace, match="`system=lantern`"):
        pick("lantern.light")
    assert pick("lantern.light", "system=lantern") == "test-receiver"


def test_a_place_without_a_receiver_and_with_another_system_does_not_count(pick, installed):
    """Otherwise an enigma2 test would be told that it can do without its receiver."""
    from dvb_testfarm.config import Device
    from dvb_testfarm.places.receiver import ReceiverPlace

    class Container(ReceiverPlace):
        receiver = False

    one = Container(Device("container", "receiver", system="lantern"))
    two = ReceiverPlace(Device("tv", "receiver", role="free"))
    needs = Needs(impact=Impact.SAFE)
    assert choose(needs, [one, two], Wanted(), NOON, {}) is two


# With pytest itself


def test_a_mark_chooses(pytester, installed, config, monkeypatch):
    import json
    from pathlib import Path

    monkeypatch.setenv("PYTHONPATH", f"{installed}:{Path(__file__).parents[1]}")
    device = {"kind": "own", "role": "free"}
    info = installed / "own-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: own\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text("[dvb_testfarm.places]\nown = own_place:Own\n")
    (installed / "own_place.py").write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(Path(__file__).parents[1] / 'core')!r})\n"
        "from fake_place import FakePlace\n"
        "from systems.lantern import Lantern\n"
        "class Own(FakePlace):\n    system = Lantern()\n"
        "    def versions(self):\n        return {'version': '3.1'}\n"
    )
    pytester.path.joinpath("devices.yaml").write_text(
        json.dumps({"enable": ["own", "lantern"], "devices": {"desk": device}})
    )
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.dut("system=lantern", impact="safe")
        def test_lantern(dut):
            assert dut.system.name == "lantern"

        @pytest.mark.dut(impact="safe")
        def test_enigma2(dut): ...
        """
    )
    result = pytester.runpytest_subprocess("-rs", "--dut-report=out", "--junitxml=junit.xml")
    result.assert_outcomes(passed=1, skipped=1)
    result.stdout.fnmatch_lines(["*desk: runs lantern*"])
    # And everything that is written about it calls it by its name.
    assert '<property name="dut.system" value="lantern"' in Path("junit.xml").read_text()
    assert "- own, lantern 3.1: 1 passed" in Path("out/statement.md").read_text()
    for name in ("report.html", "public.html"):
        assert "<dt>lantern</dt><dd>3.1</dd>" in Path("out", name).read_text()


def test_the_general_names_work_at_a_place_with_the_older_ones(installed):
    from dvb_testfarm.places.base import Place

    calls = []
    methods = {name: lambda self, *_: None for name in Place.__abstractmethods__}
    old = {
        "stop_enigma2": lambda self: calls.append("stop"),
        "start_enigma2": lambda self: calls.append("start"),
    }
    from dvb_testfarm.config import Device

    place = type("Old", (Place,), {**methods, **old})(Device("desk", "pc"))
    place.stop_program()
    place.start_program()
    assert calls == ["stop", "start"]

    place = type("Neither", (Place,), methods)(Device("desk", "greeter"))
    with pytest.raises(NotImplementedError, match="greeter cannot stop"):
        place.stop_program()
