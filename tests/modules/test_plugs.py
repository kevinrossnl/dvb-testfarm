# SPDX-License-Identifier: GPL-2.0-or-later
"""Which plug devices.yaml chooses, and a receiver whose power goes through one."""

import dataclasses
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import fake_plug
import pytest
from fake_plug import FakePlug

from dvb_testfarm.config import ConfigError, Device, load_config, parse_config
from dvb_testfarm.modules import power
from dvb_testfarm.modules.multiboot import MultibootReceiver
from dvb_testfarm.modules.power import (
    HomeAssistant,
    Plug,
    Power,
    PowerRefused,
    check_device,
    plug_of,
)
from dvb_testfarm.needs import Impact
from dvb_testfarm.outcome import NoResult
from dvb_testfarm.places.base import build_places, load_kinds
from dvb_testfarm.secrets import Secret, SecretStore

ROOT = Path(__file__).resolve().parents[2]
SOURCE = (ROOT / "src/dvb_testfarm/modules/power.py").read_text(encoding="utf-8")
DOCS = (ROOT / "docs/multiboot.md").read_text(encoding="utf-8")
HOME = {
    "power_url": "https://example.com",
    "power_switch": "switch.plug",
    "power_token": Secret("PLUG_TOKEN", "hunter2token"),
}


def device(**settings):
    return Device("test-receiver", "multiboot-receiver", settings=settings)


def install(folder, package, value="fake_plug:FakePlug", name="fake"):
    """Put a plug on this computer, as a package of somebody else."""
    info = folder / f"site/{package}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {package}\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text(f"[dvb_testfarm.plugs]\n{name} = {value}\n")
    return info.parent


@pytest.fixture
def installed(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(install(tmp_path, "fake-plug"))
    monkeypatch.setattr(FakePlug, "log", [])
    return tmp_path


# The choice


@pytest.mark.usefixtures("installed")
def test_a_plug_of_another_package():
    plug = plug_of(device(power_plug="fake", power_switch="3"))
    assert isinstance(plug, FakePlug) and plug.outlet == "3"


@pytest.mark.usefixtures("installed")
def test_it_gets_the_secret():
    token = Secret("PLUG_TOKEN", "hunter2token")
    plug = plug_of(device(power_plug="fake", power_switch="3", power_token=token))
    assert plug.token is token


def test_home_assistant_by_name_or_without_one():
    for more in ({}, {"power_plug": "home-assistant"}):
        assert isinstance(plug_of(device(**HOME, **more)), HomeAssistant)


@pytest.mark.parametrize("name", HOME)
def test_home_assistant_has_no_address_or_name_of_its_own(name):
    """What is not in devices.yaml is asked for, never made up."""
    given = {key: value for key, value in HOME.items() if key != name}
    with pytest.raises(NoResult, match=f"test-receiver: settings.{name}: is missing"):
        plug_of(device(**given))


@pytest.mark.usefixtures("installed")
@pytest.mark.parametrize(
    ("settings", "why"),
    [
        ({"power_plug": "fake"}, "settings.power_switch: is missing"),
        ({"power_plug": "fake", "power_switch": "x"}, "must be the number of an outlet"),
        (
            {"power_plug": "fake", "power_switch": "3", "power_token": Secret("PLUG_TOKEN")},
            "the secret PLUG_TOKEN has no value",
        ),
    ],
)
def test_a_plug_that_cannot_be_used(settings, why):
    with pytest.raises(NoResult, match=why) as caught:
        plug_of(device(**settings))
    assert not caught.value.repeat


def farm_with(enable=(), **settings):
    """What happens with a devices.yaml before the first test."""
    config = parse_config(
        {
            "enable": list(enable),
            "devices": {"tv": {"kind": "multiboot-receiver", "settings": settings}},
        }
    )
    return build_places(config, load_kinds(config), SecretStore({}))


@pytest.mark.usefixtures("installed")
def test_a_plug_of_another_package_is_off_until_enabled():
    """Its name in `power_plug` is not enough: that would run the code of somebody else."""
    why = r"devices.tv.settings.power_plug: comes from the package fake-plug; .*enable: \[fake\]"
    with pytest.raises(ConfigError, match=why):
        farm_with(power_plug="fake", power_switch="3")

    (place,) = farm_with(["fake"], power_plug="fake", power_switch="3")
    assert isinstance(plug_of(place.device), FakePlug)


def test_a_plug_that_is_not_enabled_is_not_loaded(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(install(tmp_path, "sly", "no_such_module:Plug"))
    with pytest.raises(ConfigError, match="allow it with"):
        farm_with(power_plug="fake")


def test_our_own_plug_needs_no_permission():
    (place,) = farm_with(power_plug="home-assistant")
    assert place.device.settings["power_plug"] == "home-assistant"


@pytest.mark.usefixtures("installed")
def test_an_unknown_plug_stops_the_run_before_the_first_test():
    with pytest.raises(ConfigError, match="power_plug: unknown plug; known: home-assistant"):
        farm_with(power_plug="toaster")


def test_two_packages_with_the_same_plug(installed, monkeypatch):
    monkeypatch.syspath_prepend(install(installed / "second", "other-plug"))
    with pytest.raises(ConfigError, match="more than one package"):
        farm_with(["fake"], power_plug="fake", power_switch="3")


def test_another_package_cannot_replace_home_assistant(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(install(tmp_path, "sly", name="home-assistant"))
    assert isinstance(plug_of(device(**HOME)), HomeAssistant)


@pytest.mark.parametrize("value", ["builtins:dict", "no_such_module:Plug", "fake_plug:Missing"])
def test_something_that_is_not_a_plug(tmp_path, monkeypatch, value):
    monkeypatch.syspath_prepend(install(tmp_path, "broken", value))
    with pytest.raises(NoResult, match="the plug fake of the package broken"):
        plug_of(device(power_plug="fake", power_switch="3"))


def test_a_plug_without_settings(tmp_path, monkeypatch):
    class Simple(Plug):
        def switch(self, on): ...

        def is_on(self): ...

    monkeypatch.setattr(fake_plug, "Simple", Simple, raising=False)
    monkeypatch.syspath_prepend(install(tmp_path, "simple", "fake_plug:Simple"))
    assert isinstance(plug_of(device(power_plug="fake")), Simple)


# Which receiver may lose its power


ALLOWED = {"role": "free", "impact": Impact.DISRUPTIVE}


def test_a_receiver_that_allows_it():
    check_device(Device("tv", "multiboot-receiver", **ALLOWED))


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        ({}, "impact: disruptive"),  # nothing said: no
        ({"role": "free"}, "impact: disruptive"),
        ({"role": "free", "impact": Impact.REVERSIBLE}, "impact: disruptive"),
        ({"impact": Impact.DISRUPTIVE}, "role: free"),  # a receiver counts as in use
        ({"role": "in-use", "impact": Impact.DISRUPTIVE}, "role: free"),
    ],
)
def test_every_other_receiver_keeps_its_power(fields, why):
    """A plug that is described is no permission to use it."""
    with pytest.raises(PowerRefused, match=why):
        check_device(Device("tv", "multiboot-receiver", settings=dict(HOME), **fields))


def test_forbidden_still_counts():
    with pytest.raises(PowerRefused, match="forbids power"):
        check_device(Device("tv", "multiboot-receiver", forbidden=("power",), **ALLOWED))


@pytest.mark.usefixtures("installed")
def test_without_permission_nothing_switches():
    """Whoever forgets to say what is allowed does not get everything."""
    guard = Power(FakePlug("3"), None)
    for switch in (guard.off, guard.on, guard.cycle, lambda: guard.cycle(lost=True)):
        with pytest.raises(PowerRefused, match="nobody said"):
            switch()
    assert FakePlug.log == []


# A receiver, without hardware


@pytest.fixture
def wired(installed, multi, place, monkeypatch):
    """A receiver in a directory; the fake plug really takes its power away."""
    monkeypatch.setattr(FakePlug, "moves", staticmethod(lambda on: on and multi.power_cut()))
    return place(enable=["fake"], settings={"power_plug": "fake", "power_switch": "3"})


def guard_of(place):
    return Power(plug_of(place.device), place.ssh, allowed=lambda: check_device(place.device))


only_sh = pytest.mark.parametrize("receiver", ["sh"], indirect=True)


@only_sh
def test_off_on_cycle_and_measure(wired, multi):
    guard = guard_of(wired)
    starts = multi.boot["starts"]

    guard.off()
    assert not guard.is_on and guard.watts() == 0
    guard.on()
    assert guard.is_on and guard.watts() == fake_plug.IDLE
    guard.cycle()

    assert FakePlug.log == [False, True, False, True]
    assert multi.boot["starts"] == starts + 2


@only_sh
def test_refused_while_the_storage_is_written_to(wired, multi):
    stats = multi.root / "proc/diskstats"
    stats.write_text(stats.read_text().replace(" 700 5 0 ", " 700 5 1 "))  # not finished yet
    guard = guard_of(wired)

    for switch in (guard.off, guard.cycle, lambda: guard.cycle(lost=True)):
        with pytest.raises(PowerRefused, match="sda is written to"):
            switch()
    assert FakePlug.log == []


@only_sh
@pytest.mark.parametrize("change", [{"role": "in-use"}, {"role": None}, {"impact": Impact.SAFE}])
def test_a_receiver_that_hangs_does_not_get_there_either(wired, change, monkeypatch):
    """The way back from a test image uses the plug by itself, so it asks as well."""
    wired.device = dataclasses.replace(wired.device, **change)
    wired.say = print
    monkeypatch.setattr(type(wired), "before_power_off", lambda self: None)
    with pytest.raises(NoResult, match="Switch the receiver off and on"):
        wired._cycle(NoResult("connection", "no answer"))
    assert FakePlug.log == []


@only_sh
def test_refused_when_nobody_can_see_what_is_written(wired, multi):
    (multi.root / "proc/diskstats").unlink()
    with pytest.raises(RuntimeError, match="a check on the receiver ended"):
        guard_of(wired).cycle()
    assert FakePlug.log == []


# The settings, the example and the page


@only_sh
def test_the_kind_of_place_knows_every_setting(wired):
    assert wired.device.settings["power_plug"] == "fake"
    assert power.SETTINGS.items() <= MultibootReceiver.settings.items()


def test_the_example():
    config = load_config(ROOT / "examples/power.yaml")
    kinds = {"multiboot-receiver": MultibootReceiver}
    (place,) = build_places(config, kinds, SecretStore({"TEST_PLUG_TOKEN": "hunter2token"}))
    check_device(place.device)
    plug = plug_of(place.device)

    assert isinstance(plug, HomeAssistant) and plug.measures
    address = urlsplit(place.device.settings["power_url"])
    assert address.hostname == "home-assistant.example.com"
    assert "examples/power.yaml" in DOCS


def test_the_code_names_no_home():
    assert set(re.findall(r"https?://([\w.-]+)", SOURCE)) <= {
        "home-assistant.example.com",
        "example.com",
    }


def test_the_plug_on_the_page(tmp_path):
    """Somebody copies it, so it has to work."""
    (source,) = re.findall(r"```python\n(\"\"\"The plug.*?)```", DOCS, re.DOTALL)
    names = {}
    exec(compile(source, "docs/multiboot.md", "exec"), names)
    (kind,) = [
        value
        for value in names.values()
        if isinstance(value, type) and issubclass(value, Plug) and value is not Plug
    ]
    for name in kind.required:
        assert name in power.SETTINGS
    log = tmp_path / "log"
    names["COMMAND"] = ["sh", "-c", f'echo "$@" >>{log}; echo on', "outlet"]
    plug = kind.from_settings({**dict.fromkeys(power.SETTINGS), "power_switch": "3"})
    plug.switch(True)
    assert plug.is_on()
    assert log.read_text().splitlines()[0] == "3 on"
    assert subprocess.run(names["COMMAND"], check=True, capture_output=True).stdout == b"on\n"
