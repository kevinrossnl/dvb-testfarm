# SPDX-License-Identifier: GPL-2.0-or-later
"""What a test can ask for, and which place it then gets."""

from datetime import UTC, datetime

import pytest
from fake_place import FakePlace, FakeReceiver

from dvb_testfarm.config import parse_config
from dvb_testfarm.needs import Impact, MarkError, Need, Needs, NoPlace, Wanted, choose
from dvb_testfarm.outcome import NoResult, Reason

NOON = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "properties", "fits"),
    [
        ("power.metering", {"power.metering": True}, True),
        ("power.metering", {"power.metering": False}, False),
        ("power.metering", {}, False),
        ("tuners", {"tuners": 0}, False),
        ("tuners>=2", {"tuners": 2}, True),
        ("tuners >= 2", {"tuners": 1}, False),
        ("tuners>=2", {"tuners": True}, False),
        ("tuners>=2", {"tuners": "many"}, False),
        ("tuners=2", {"tuners": 2}, True),
        ("signal.symbolrate>=22000", {"signal.symbolrate": [5000, 27500]}, True),
        ("satellite.position=19.2E", {"satellite.position": ["19.2e", "28.2E"]}, True),
        ("satellite.position=13.0E", {"satellite.position": ["19.2E", "28.2E"]}, False),
        ("satellite.transponder=T2-MI", {"satellite.transponder": "t2-mi"}, True),
        ("receiver=false", {"receiver": False}, True),
    ],
)
def test_need(text, properties, fits):
    assert Need.parse(text).fits(properties) is fits


@pytest.mark.parametrize("text", ["", "two words", "tuners>=many", "=2", "tuners>2", "tuners=", 5])
def test_need_that_cannot_be_read(text):
    with pytest.raises(MarkError, match="cannot read the need"):
        Need.parse(text)


def marks(*levels):
    """Turn marks into (level, mark) pairs, the closest level first."""
    return [(level, mark.mark) for level, group in enumerate(levels) for mark in group]


def test_marks_add_up_and_the_closest_impact_wins():
    needs = Needs.from_marks(
        marks(
            [pytest.mark.dut("tuners>=2", prefer="hdmi.capture", impact="safe")],
            [pytest.mark.dut("receiver", impact="disruptive", does="Writes an image.")],
        )
    )

    assert [need.text for need in needs.must] == ["tuners>=2", "receiver"]
    assert [need.text for need in needs.prefer] == ["hdmi.capture"]
    assert needs.impact is Impact.SAFE


def test_highest_impact_wins_on_the_same_level():
    group = [
        pytest.mark.dut(impact="safe"),
        pytest.mark.dut(impact="disruptive", does="Writes an image."),
    ]

    for order in (group, group[::-1]):
        needs = Needs.from_marks(marks(order))
        assert (needs.impact, needs.does) == (Impact.DISRUPTIVE, "Writes an image.")


@pytest.mark.parametrize(
    ("mark", "message"),
    [
        (pytest.mark.dut(impact="harmless"), "impact must be one of"),
        (pytest.mark.dut(impact="disruptive"), "say what it does"),
        (pytest.mark.dut(prefers=["x"]), "prefers"),
        (pytest.mark.dut(actions=["Re boot"]), "action"),
        (pytest.mark.dut(does="Something"), "without impact"),
    ],
)
def test_mark_that_cannot_be_used(mark, message):
    with pytest.raises(MarkError, match=message):
        Needs.from_marks(marks([mark]))


def places(**devices):
    config = parse_config({"devices": devices})
    kinds = {"pc": FakePlace, "receiver": FakeReceiver}
    return [kinds[device.kind](device) for device in config.devices]


def needs(*must, impact="safe", **more):
    return Needs.from_marks(marks([pytest.mark.dut(*must, impact=impact, **more)]))


def pick(asked, available, wanted=None, now=NOON, set_aside=()):
    return choose(asked, available, wanted or Wanted(), now, dict(set_aside)).device.name


FREE = {"kind": "receiver", "role": "free"}


def test_nothing_offers_what_is_needed():
    with pytest.raises(NoPlace) as caught:
        pick(needs("tuners>=2", "hdmi.capture"), places(pc={"kind": "pc"}, tv=FREE))

    assert "pc: does not offer tuners>=2, hdmi.capture" in str(caught.value)
    assert "tv: does not offer tuners>=2, hdmi.capture" in str(caught.value)


def test_most_preferences_win():
    available = places(
        one={"kind": "pc", "properties": {"a": True}},
        two={"kind": "pc", "properties": {"a": True, "b": True}},
        three={"kind": "pc", "properties": {"b": True}},
    )

    assert pick(needs(prefer=["a", "b"]), available) == "two"


def test_equal_places_keep_the_order_of_the_file():
    assert pick(needs(), places(one={"kind": "pc"}, two={"kind": "pc"})) == "one"
    assert pick(needs(), places(two={"kind": "pc"}, one={"kind": "pc"})) == "two"


def test_never_on_a_receiver_when_it_can_do_without():
    available = places(tv={**FREE, "properties": {"a": True}}, pc={"kind": "pc"})

    assert pick(needs(prefer="a"), available) == "pc"
    # Not even when that other place cannot be used now.
    with pytest.raises(NoResult) as caught:
        pick(needs(), available, set_aside={"pc": "does not start"})
    assert caught.value.reason is Reason.UNHEALTHY
    assert "pc: set aside: does not start" in str(caught.value)
    assert "tv: a receiver, and this test can do without (pc)" in str(caught.value)
    with pytest.raises(NoPlace, match="can do without"):
        pick(needs(), available, Wanted(labels=("nothing",)))


def test_user_can_ask_for_a_receiver():
    available = places(
        pc={"kind": "pc"}, tv=FREE, other={**FREE, "labels": ["uhd"], "model": "example-4k"}
    )

    assert pick(needs(), available, Wanted(names=("tv",))) == "tv"
    assert pick(needs(), available, Wanted(needs=(Need.parse("receiver"),))) == "tv"
    asked = Wanted(needs=(Need.parse("receiver"), Need.parse("model=example-4k")))
    assert pick(needs(), available, asked) == "other"
    # Both allowed and equal: the one without a receiver.
    assert pick(needs(), available, Wanted(names=("tv", "pc"))) == "pc"
    # Both allowed, but the receiver is preferred.
    assert pick(needs(prefer="receiver"), available, Wanted(names=("tv", "pc"))) == "tv"


def test_a_label_alone_does_not_ask_for_a_receiver():
    available = places(pc={"kind": "pc"}, tv={**FREE, "labels": ["uhd"]})

    with pytest.raises(NoPlace, match="pc: not chosen on the command line; tv: a receiver"):
        pick(needs(), available, Wanted(labels=("uhd",)))
    assert pick(needs("receiver"), available, Wanted(labels=("uhd",))) == "tv"


def test_device_in_use_needs_consent_by_name():
    # A receiver without a role counts as in use.
    for device in ({"kind": "receiver"}, {"kind": "receiver", "role": "in-use"}):
        available = places(tv=device)
        with pytest.raises(NoPlace, match="tv: in use.*--dut-allow-in-use=tv"):
            pick(needs(), available, Wanted(names=("tv",)))
        assert pick(needs(), available, Wanted(in_use_ok=("tv",))) == "tv"

    assert pick(needs(), places(pc={"kind": "pc"})) == "pc"


def test_outside_the_time_window():
    window = {"from": "22:00", "to": "06:00", "timezone": "Europe/Amsterdam"}
    available = places(tv={**FREE, "windows": [window]})

    with pytest.raises(NoPlace, match="tv: outside its time windows.*22:00-06:00"):
        pick(needs(), available)
    assert pick(needs(), available, now=datetime(2026, 7, 1, 20, 30, tzinfo=UTC)) == "tv"


def test_impact_needs_the_option_and_the_device():
    careful = places(tv=FREE)
    willing = places(tv={**FREE, "impact": "disruptive"})
    asked = needs(impact="disruptive", does="Writes an image.")

    with pytest.raises(NoPlace, match="disruptive.*--dut-impact=disruptive.*Writes an image"):
        pick(asked, willing)
    with pytest.raises(NoPlace, match="tv: allows safe tests only"):
        pick(asked, careful, Wanted(impact=Impact.DISRUPTIVE))
    assert pick(asked, willing, Wanted(impact=Impact.DISRUPTIVE)) == "tv"
    with pytest.raises(NoPlace, match="reversible.*--dut-impact=reversible"):
        pick(needs(impact="reversible"), willing)


def test_unknown_impact_never_runs_on_a_receiver():
    silent = Needs.from_marks([])
    willing = {**FREE, "impact": "disruptive"}

    assert pick(silent, places(pc={"kind": "pc"})) == "pc"
    with pytest.raises(NoPlace, match="tv: a receiver, and the test does not state its impact"):
        pick(
            silent,
            places(tv=willing),
            Wanted(names=("tv",), impact=Impact.DISRUPTIVE, in_use_ok=("tv",)),
        )


def test_forbidden_action():
    available = places(tv={**FREE, "forbidden": ["mute"]}, other=FREE)

    assert pick(needs(), available) == "tv"
    assert pick(needs(actions=["mute"]), available) == "other"
    with pytest.raises(NoPlace, match="tv: forbids mute"):
        pick(needs(actions="mute"), available[:1])


def test_without_any_place():
    with pytest.raises(NoPlace, match="no devices"):
        pick(needs(), [])


def test_a_place_can_say_why_it_never_offers_something(monkeypatch):
    why = {"tuners": "there is no tuner here"}
    monkeypatch.setattr(FakePlace, "why_not", lambda self, need: why.get(need.name, ""))

    with pytest.raises(NoPlace) as caught:
        pick(needs("tuners>=2", "power"), places(pc={"kind": "pc"}))

    assert "pc: does not offer tuners>=2 (there is no tuner here), power" in str(caught.value)
