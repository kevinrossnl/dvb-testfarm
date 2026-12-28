# SPDX-License-Identifier: GPL-2.0-or-later
"""A test with two devices: `dut` and `other_dut`. docs/recording.md explains it.

    @pytest.mark.dut("tuners>=2", impact="safe")
    @pytest.mark.other_dut("signal.cable")
    def test_both(dut, other_dut): ...

Two rounds that each hold one of two receivers, and wait for the other one, would wait for
nothing. So every round takes them in the same order, whatever the test calls them and
whatever the order in devices.yaml: that of their addresses. Then the round that has the
first one also gets the second one, sooner or later.
"""

import dataclasses
import warnings

import pytest

from .needs import MarkError, Needs, NoPlace, choose

NAME = "other_dut"
PLACES = pytest.StashKey[list]()


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "other_dut(*needs, prefer=[]): what a test needs of its second device, the fixture"
        " `other_dut`; the rest of the `dut` mark counts for both",
    )


@pytest.fixture
def other_dut(dut, request):
    """The second device under test. It is another one than `dut`."""
    places = request.node.stash.get(PLACES, None)
    if not places:
        pytest.fail("`other_dut` works only with the `dut` of dvb-testfarm", pytrace=False)
    return places[1]


@pytest.hookimpl(tryfirst=True)
def pytest_collection_finish(session):
    for item in session.items:
        if NAME not in getattr(item, "fixturenames", ()) and any(
            mark.name == NAME for mark in item.own_markers
        ):
            warnings.warn(
                pytest.PytestWarning(
                    f"{item.nodeid} has an `other_dut` mark but does not use the fixture"
                    " `other_dut`; the mark does nothing"
                ),
                stacklevel=1,
            )


def all_needs(item, needs):
    """Return what each device of this test must offer: of `dut`, and of `other_dut` if used."""
    if NAME not in item.fixturenames:
        return [needs]
    marks = [(0, mark) for mark in item.iter_markers(NAME)]
    if any(set(mark.kwargs) - {"prefer"} for _, mark in marks):
        raise MarkError(
            f"{item.nodeid}: the mark `other_dut` knows only `prefer`; what the `dut` mark"
            " says about impact and actions counts for both devices"
        )
    other = Needs.from_marks(marks)
    return [needs, dataclasses.replace(needs, must=other.must, prefer=other.prefer)]


def same_device(one, other):
    """Tell whether two places are the same receiver, also when it is described twice."""
    addresses = [place.device.address for place in (one, other)]
    return one is other or (None not in addresses and address(one) == address(other))


def address(place):
    return (place.device.address or "").lower(), place.device.settings.get("port", 22)


def choose_all(wanted, places, *rest):
    """Return a place for each of these needs, all different; `rest` is as for `choose`."""
    first, *others = wanted
    if not others:
        return [choose(first, places, *rest)]
    (second,) = others
    left, why = list(places), None
    while True:
        try:
            place = choose(first, left, *rest)
        except NoPlace:
            if why is None:
                raise
            raise why from None  # the first device is there, but no second one with it
        try:
            free = [other for other in places if not same_device(place, other)]
            return [place, choose(second, free, *rest)]
        except NoPlace as error:
            why = why or NoPlace(f"besides {place.device.name}, for `other_dut`: {error}")
        left.remove(place)  # the other one may need exactly this device


def order(place):
    """Return the key by which places are taken: the same for everybody who shares them."""
    return place.device.address is None, address(place), place.device.name
