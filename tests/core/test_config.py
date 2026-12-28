# SPDX-License-Identifier: GPL-2.0-or-later
"""devices.yaml: what is accepted, and what the message says when it is not."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fake_place import FakePlace, FakeReceiver

from dvb_testfarm.config import ConfigError, load_config, parse_config
from dvb_testfarm.needs import Impact
from dvb_testfarm.places.base import build_places, load_kinds
from dvb_testfarm.secrets import SecretStore

EXAMPLE = Path(__file__).resolve().parents[2] / "examples/devices.yaml"


def load(tmp_path, text):
    path = tmp_path / "devices.yaml"
    path.write_text(text, encoding="utf-8")
    return load_config(path)


def error(tmp_path, text):
    with pytest.raises(ConfigError) as caught:
        load(tmp_path, text)
    return str(caught.value)


def test_example_is_valid():
    config = load_config(EXAMPLE)

    assert {device.kind for device in config.devices} == {"pc", "receiver"}
    assert any(device.settings for device in config.devices)


def test_every_field(tmp_path):
    (device,) = load(
        tmp_path,
        """
        devices:
          tv:
            kind: receiver
            model: example-4k
            address: 192.0.2.10
            properties: {tuners: 2, satellite.position: [19.2E, 28.2E]}
            labels: [uhd]
            role: free
            windows:
              - {from: 22:00, to: 06:00, days: [fri], timezone: Europe/Amsterdam}
            forbidden: [mute]
            impact: reversible
            max_wait: 90
            on_unhealthy: recover
            settings: {port: 22}
        """,
    ).devices

    assert (device.name, device.kind, device.model) == ("tv", "receiver", "example-4k")
    assert device.address == "192.0.2.10"
    assert device.properties == {"tuners": 2, "satellite.position": ["19.2E", "28.2E"]}
    assert (device.labels, device.role, device.forbidden) == (("uhd",), "free", ("mute",))
    assert (device.impact, device.max_wait) == (Impact.REVERSIBLE, 90)
    assert (device.on_unhealthy, device.settings) == ("recover", {"port": 22})
    assert device.windows[0].text == "22:00-06:00 Europe/Amsterdam on fri"


def test_defaults_are_careful(tmp_path):
    (device,) = load(tmp_path, "devices: {tv: {kind: receiver}}").devices

    assert device.role is None  # the place decides; a receiver counts as in use
    assert (device.impact, device.on_unhealthy) == (Impact.SAFE, "set-aside")


@pytest.mark.parametrize(
    ("field", "path", "message"),
    [
        ("colour: red", "devices.tv.colour", "unknown field"),
        ("model: 4", "devices.tv.model", "must be text"),
        ("role: mine", "devices.tv.role", "must be one of free, in-use"),
        ("impact: yes", "devices.tv.impact", "must be one of safe, reversible, disruptive"),
        ("max_wait: soon", "devices.tv.max_wait", "must be a number of seconds"),
        ("max_wait: -1", "devices.tv.max_wait", "must be a number of seconds"),
        ("max_wait: .nan", "devices.tv.max_wait", "must be a number of seconds"),
        ("on_unhealthy: pray", "devices.tv.on_unhealthy", "must be one of set-aside"),
        ("labels: uhd", "devices.tv.labels", "must be a list"),
        ("labels: [uhd, 4]", "devices.tv.labels[1]", "must be text"),
        ("forbidden: [Mute It]", "devices.tv.forbidden[0]", "lower case"),
        ("properties: [tuners]", "devices.tv.properties", "must be a mapping"),
        ("properties: {Two Tuners: 2}", "devices.tv.properties", "name of a property"),
        ("properties: {tuners: {a: 1}}", "devices.tv.properties.tuners", "must be"),
        ("properties: {receiver: false}", "devices.tv.properties.receiver", "is filled in"),
        ("settings: {a: {b: 1}}", "devices.tv.settings.a", "must be"),
        ("windows: [{from: '22:00'}]", "devices.tv.windows[0].to", "is missing"),
        (
            "windows: [{from: '25:00', to: '06:00', timezone: UTC}]",
            "devices.tv.windows[0].from",
            "must be a time",
        ),
        (
            "windows: [{from: '06:00', to: '06:00', timezone: UTC}]",
            "devices.tv.windows[0]",
            "the same",
        ),
        (
            "windows: [{from: '22:00', to: '06:00', timezone: Mars/Base}]",
            "devices.tv.windows[0].timezone",
            "is not known on this computer",
        ),
        (
            "windows: [{from: '22:00', to: '06:00', timezone: UTC, days: [friday]}]",
            "devices.tv.windows[0].days[0]",
            "must be one of mon",
        ),
    ],
)
def test_error_names_the_field(tmp_path, field, path, message):
    text = error(tmp_path, f"devices:\n  tv:\n    kind: receiver\n    {field}\n")

    assert f"devices.yaml: {path}: " in text
    assert message in text


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "must be a mapping"),
        ("devices: {}", "devices: must be a mapping with at least one"),
        ("devices: {tv: {}}", "devices.tv.kind: is missing"),
        ("devices: {tv one: {kind: pc}}", "devices: the name of a device"),
        ("device: {tv: {kind: pc}}", "device: unknown field"),
        ("devices:\n  tv: {kind: pc}\n  tv: {kind: receiver}", "line 3: the key is there twice"),
        ("devices: [", "line 1"),
        ("devices: !!python/name:os.system x", "line 1"),
        ("devices: {? [a, b] : 1}", "line 1"),
    ],
)
def test_error_in_the_file_itself(tmp_path, text, message):
    assert message in error(tmp_path, text)


def test_file_that_is_not_there(tmp_path):
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(tmp_path / "nothing.yaml")


# Time windows


def is_open(when, **window):
    window = {"from": "22:00", "to": "06:00", "timezone": "Europe/Amsterdam", **window}
    config = parse_config({"devices": {"tv": {"kind": "receiver", "windows": [window]}}})
    return config.devices[0].is_open(datetime(*when, tzinfo=UTC))


def test_window_over_midnight():
    # In July it is two hours later in Amsterdam than in UTC.
    assert not is_open((2026, 7, 1, 19, 59))
    assert is_open((2026, 7, 1, 20, 0))
    assert is_open((2026, 7, 1, 22, 30))
    assert is_open((2026, 7, 2, 3, 59))
    assert not is_open((2026, 7, 2, 4, 0))


def test_window_follows_winter_time():
    assert not is_open((2026, 12, 1, 20, 30))
    assert is_open((2026, 12, 1, 21, 0))


def test_day_of_a_window_is_the_day_it_starts():
    # 3 July 2026 is a Friday.
    assert is_open((2026, 7, 3, 21, 0), days=["fri"])
    assert is_open((2026, 7, 4, 3, 0), days=["fri"])
    assert not is_open((2026, 7, 3, 3, 0), days=["fri"])
    assert not is_open((2026, 7, 4, 21, 0), days=["fri"])


def test_window_within_a_day():
    day = {"from": "09:00", "to": "17:00", "timezone": "UTC"}

    assert is_open((2026, 7, 1, 9, 0), **day)
    assert not is_open((2026, 7, 1, 17, 0), **day)


# Kinds of places


class Entry:
    def __init__(self, name, package, place=None):
        self.name, self.place = name, place
        self.dist = type("Dist", (), {"name": package})
        self.value = "somewhere"

    def load(self):
        assert self.place, "loaded without being asked"
        return self.place


def places(config, *entries):
    return build_places(config, load_kinds(config, entries), SecretStore({}))


def test_own_kinds_are_there():
    config = parse_config({"devices": {"desk": {"kind": "pc"}}})

    (place,) = places(config, Entry("pc", "dvb-testfarm", FakePlace), Entry("other", "elsewhere"))

    assert isinstance(place, FakePlace)
    assert place.offered["kind"] == "pc"
    assert place.offered["receiver"] is False


def test_kind_from_another_package_is_off_until_enabled():
    devices = {"devices": {"desk": {"kind": "fake"}}}
    entry = Entry("fake", "elsewhere", FakePlace)

    with pytest.raises(ConfigError, match="devices.desk.kind: .*package elsewhere.*enable: "):
        places(parse_config(devices), entry)
    (place,) = places(parse_config({"enable": ["fake"], **devices}), entry)

    assert isinstance(place, FakePlace)


def test_another_package_cannot_replace_our_kind():
    config = parse_config({"enable": ["pc"], "devices": {"desk": {"kind": "pc"}}})

    (place,) = places(config, Entry("pc", "elsewhere"), Entry("pc", "dvb-testfarm", FakePlace))

    assert isinstance(place, FakePlace)


def test_two_packages_with_the_same_kind():
    config = parse_config({"enable": ["fake"], "devices": {"desk": {"kind": "fake"}}})

    with pytest.raises(ConfigError, match="more than one package"):
        places(config, Entry("fake", "one", FakePlace), Entry("fake", "two", FakePlace))


def test_unknown_kind():
    config = parse_config({"devices": {"desk": {"kind": "toaster"}}})

    with pytest.raises(ConfigError, match="devices.desk.kind: unknown kind.*known: pc"):
        places(config, Entry("pc", "dvb-testfarm", FakePlace))


def test_enabled_but_not_installed():
    config = parse_config({"enable": ["fake"], "devices": {"desk": {"kind": "pc"}}})

    with pytest.raises(ConfigError, match=r"enable\[0\]: is not installed"):
        places(config, Entry("pc", "dvb-testfarm", FakePlace))


def test_settings_are_checked_by_the_kind_of_place():
    def build(settings):
        config = parse_config({"devices": {"tv": {"kind": "tv", "settings": settings}}})
        return places(config, Entry("tv", "dvb-testfarm", FakeReceiver))

    with pytest.raises(ConfigError, match=r"devices.tv.settings.prot: unknown setting.*journal"):
        build({"prot": 1})
    with pytest.raises(ConfigError, match="devices.tv.settings.journal: must be text"):
        build({"journal": 1})


def test_configured_property_wins_from_the_place():
    config = parse_config(
        {
            "devices": {
                "desk": {
                    "kind": "pc",
                    "properties": {"tuners": 1},
                    "settings": {"script": '{"properties": {"tuners": 8, "skins": true}}'},
                }
            }
        }
    )

    (place,) = places(config, Entry("pc", "dvb-testfarm", FakePlace))

    assert (place.offered["tuners"], place.offered["skins"]) == (1, True)
