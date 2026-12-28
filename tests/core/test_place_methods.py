# SPDX-License-Identifier: GPL-2.0-or-later
"""A place that cannot do something says so, instead of pretending."""

import dataclasses

import pytest

from dvb_testfarm.places.base import Place, Result


@pytest.mark.parametrize(
    ("method", "arguments"),
    [("run", (["true"],)), ("read", ("/etc/issue",)), ("write", ("/tmp/example", b"text"))],
)
def test_a_missing_method_names_the_kind(method, arguments):
    class Device:
        kind = "example"

    class Example(Place):
        prepare = health = snapshot = restore = compare = release = None

    place = Example(Device())
    with pytest.raises(NotImplementedError, match="^example cannot "):
        getattr(place, method)(*arguments)


def test_a_result_cannot_be_changed():
    with pytest.raises(dataclasses.FrozenInstanceError):
        Result(0, "", "").code = 1
