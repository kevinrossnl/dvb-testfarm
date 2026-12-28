# SPDX-License-Identifier: GPL-2.0-or-later
"""How a system is found, and what devices.yaml says about it."""

import pytest

from dvb_testfarm import systems
from dvb_testfarm.config import ConfigError, parse_config
from dvb_testfarm.places.base import build_places, load_kinds
from dvb_testfarm.places.receiver import ReceiverPlace
from dvb_testfarm.secrets import SecretStore
from dvb_testfarm.systems import registry

from .lantern import Lantern


class Entry:
    def __init__(self, name, package, system=None):
        self.name, self.system = name, system
        self.dist = type("Dist", (), {"name": package})

    def load(self):
        assert self.system, "loaded without being asked"
        return self.system


def places(data):
    config = parse_config(data)
    return build_places(config, load_kinds(config), SecretStore({}))


def test_a_receiver_runs_enigma2_when_nothing_is_said():
    (place,) = places({"devices": {"tv": {"kind": "receiver"}}})

    assert (place.system.name, place.offered["system"]) == ("enigma2", "enigma2")
    assert place.offered["enigma2.python"] is True


def test_enigma2_can_be_named():
    (place,) = places({"devices": {"tv": {"kind": "receiver", "system": "enigma2"}}})
    assert place.system.name == "enigma2"


def test_a_system_of_another_package_is_off_until_enabled(place):
    with pytest.raises(ConfigError, match="devices.test-receiver.system: .*lantern.*enable: "):
        place(enable=())

    assert isinstance(place().system, Lantern)


def test_a_system_that_is_not_enabled_is_not_loaded():
    config = parse_config({"devices": {"tv": {"kind": "receiver", "system": "other"}}})
    with pytest.raises(ConfigError, match="allow it with"):
        registry.check(config, [Entry("other", "elsewhere")])


def test_an_unknown_system():
    with pytest.raises(ConfigError, match="devices.tv.system: unknown system; known: enigma2"):
        places({"devices": {"tv": {"kind": "receiver", "system": "toaster"}}})


def test_another_package_cannot_replace_our_system():
    entries = [Entry("enigma2", "elsewhere"), Entry("enigma2", "dvb-testfarm", Lantern)]
    with pytest.raises(ConfigError, match="calls itself lantern"):
        registry.load("enigma2", entries)


def test_two_packages_with_the_same_system():
    config = parse_config(
        {"enable": ["lantern"], "devices": {"tv": {"kind": "receiver", "system": "lantern"}}}
    )
    with pytest.raises(ConfigError, match="more than one package"):
        registry.check(config, [Entry("lantern", "one"), Entry("lantern", "two")])


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"program": ""}, "must have `program`"),
        ({"stop": ""}, "must have `stop`"),
        ({"program": "a-very-long-program"}, "at most 15 characters"),
    ],
)
def test_a_system_that_is_not_complete(fields, message):
    broken = type("Broken", (Lantern,), fields)
    with pytest.raises(ConfigError, match=message):
        registry.load("lantern", [Entry("lantern", "elsewhere", broken)])


def test_something_that_is_not_a_system():
    with pytest.raises(ConfigError, match="is not a System"):
        registry.load("lantern", [Entry("lantern", "elsewhere", dict)])


def test_the_settings_of_the_system_count(place):
    assert place({"lantern_colour": "red"}).device.settings["lantern_colour"] == "red"
    with pytest.raises(ConfigError, match="lantern_colour: must be text"):
        place({"lantern_colour": 1})
    with pytest.raises(ConfigError, match="enigma2_source: unknown setting"):
        place({"enigma2_source": "~/enigma2"})


def test_a_kind_with_a_system_of_its_own_has_no_choice(installed):
    (place,) = places({"devices": {"desk": {"kind": "pc"}}})
    assert place.offered["system"] == "enigma2"

    with pytest.raises(ConfigError, match="devices.desk.system: a device of the kind pc"):
        places({"enable": ["lantern"], "devices": {"desk": {"kind": "pc", "system": "lantern"}}})


def test_a_kind_without_a_system():
    (place,) = places({"devices": {"desk": {"kind": "satip-client"}}})
    assert place.offered["system"] is None


def test_the_system_is_not_a_property_to_fill_in():
    with pytest.raises(ConfigError, match="properties.system: is filled in"):
        parse_config({"devices": {"tv": {"kind": "receiver", "properties": {"system": "x"}}}})


def test_the_group_has_enigma2():
    (entry,) = [one for one in registry.entries() if one.name == systems.DEFAULT]
    assert issubclass(entry.load(), systems.System)
    assert "enigma2_source" not in ReceiverPlace.settings
