# SPDX-License-Identifier: GPL-2.0-or-later
"""The descriptions of models, and choosing a comparable one."""

import importlib.util
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from dvb_testfarm.compat import models
from dvb_testfarm.compat.models import ModelError, comparable, read_models
from dvb_testfarm.config import Device, parse_config
from dvb_testfarm.needs import Need, Needs, NoPlace, Wanted, choose
from dvb_testfarm.places.receiver import ReceiverPlace

ROOT = Path(__file__).resolve().parents[2]
FILES = sorted((ROOT / "models").glob("*.yaml"))
MAC = re.compile(r"\b[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}\b")
ADDRESS = "https://example.com/example/project/blob/" + "a" * 40 + "/machine.conf"
EXAMPLE = f"""\
title: Example 4K
sources: {{machine: {ADDRESS}}}
facts:
  chip: {{value: example1, source: machine}}
  drivers: {{value: example-modules, source: machine}}
  tuners: unknown
"""


def checker():
    """The privacy check of this repository, without a list of words."""
    path = ROOT / "tools/privacy_check.py"
    spec = importlib.util.spec_from_file_location("privacy_check", path)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool.Checker({})


CHECKER = checker()


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A folder with models of our own, in place of the real one."""
    monkeypatch.setattr(models, "models_folder", lambda: tmp_path)
    read_models.cache_clear()
    yield tmp_path
    read_models.cache_clear()


def write(folder, name="example4k", old="", new=""):
    assert old in EXAMPLE
    (folder / f"{name}.yaml").write_text(EXAMPLE.replace(old, new) if old else EXAMPLE)


def place(name, model, **more):
    return ReceiverPlace(Device(name=name, kind="receiver", model=model, role="free", **more))


def chosen(places, *must, prefer=()):
    needs = Needs(tuple(map(Need.parse, must)), tuple(map(Need.parse, prefer)), impact=0)
    return choose(needs, places, Wanted(), datetime.now(UTC), {}).device.name


# The real descriptions


def test_the_solo_4k_is_described():
    solo = read_models()["vusolo4k"]

    assert solo.title == "Vu+ Solo 4K"
    assert solo.family == ("bcm7376", "vuplus-dvb-proxy-vusolo4k")
    assert "tuners" in solo.unknown
    assert "KEY_OK" in solo.facts["remote.keys"]


def test_every_fact_has_a_source_that_stays_the_same():
    for model in read_models().values():
        assert set(model.sources) - {"start_files"} == set(model.facts), model.name
        assert all(models.SOURCE.fullmatch(address) for address in model.sources.values())


def test_a_start_file_names_the_storage_of_the_model():
    with_files = [model for model in read_models().values() if model.start_files]

    assert with_files
    for model in with_files:
        root = f"root=/dev/{model.facts['storage.root']} "
        assert all(root in text for text in model.start_files.values()), model.name


def test_the_models_are_installed_without_a_clone():
    assert '"share/dvb-testfarm/models" = ["models/*.yaml"]' in (
        (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )


@pytest.mark.parametrize("name", ["vuzero4k", "vuduo4k", "vuuno4k", "vuuno4kse", "dm800se"])
def test_the_enigma2_models_are_described(name):
    model = read_models()[name]

    assert model.facts["machine"] == name
    assert model.facts["drivers"].endswith(name)
    assert "KEY_OK" in model.facts["remote.keys"]


def test_a_model_that_runs_neutrino_is_described():
    model = read_models()["kronos_v2"]

    assert "Trinity Duo" in model.title
    assert model.family == ("kronos", "coolstream-drivers")


@pytest.mark.parametrize("name", read_models())
def test_every_model_answers_the_same_questions(name):
    """`unknown` is an answer; leaving a question out is not."""
    model = read_models()[name]
    asked = {"tuner.kinds", "multiboot", "multiboot.slots", "diseqc"}
    asked |= {"power.deep-standby", "power.wake-on-lan"}

    assert asked - set(model.facts) - set(model.unknown) == set()


@pytest.mark.parametrize("name", read_models())
def test_the_slots_are_those_of_the_start_files(name):
    model = read_models()[name]
    numbered = [file for file in model.start_files if re.fullmatch(r"STARTUP_\d+", file)]
    if not numbered:
        pytest.skip("this model has no start files")

    assert model.facts["multiboot.slots"] == len(numbered)


# Nothing private


def private_parts(text):
    """Return what does not belong in a description of a model, as (line, reason)."""
    found = list(CHECKER.text_reasons(text))
    for number, line in enumerate(text.splitlines(), 1):
        if MAC.search(line):
            found.append((number, "a hardware address"))
        for address in re.findall(r"\w+://\S+", line):
            if not address.startswith("https://github.com/"):
                found.append((number, "an address that is not a public source"))
    return found


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
def test_nothing_private_is_in_a_model(path):
    assert private_parts(path.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("# at 10.0" + ".0.7", "a network address"),
        ("# 00:00:5E:00" + ":53:01", "a hardware address"),
        ("# https://device.example.com/", "an address that is not a public source"),
    ],
)
def test_the_search_for_private_things_finds_them(line, reason):
    assert (2, reason) in private_parts(f"title: Example\n{line}\n")


# Another model, without a change in the code


def test_a_file_is_all_that_a_new_model_takes(folder):
    write(folder)
    write(folder, "example4kplus")

    assert comparable(read_models()["example4k"]) == ["example4k", "example4kplus"]
    assert chosen([place("one", "example4kplus")], "model.chip=example1") == "one"


def test_an_unknown_chip_makes_no_family(folder):
    for name in ("one", "two"):
        write(folder, name, "{value: example1, source: machine}", "unknown")

    assert comparable(read_models()["one"]) == ["one"]


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("source: machine}\n  drivers", "source: forum}\n  drivers", "facts.chip: its source"),
        ("a" * 40, "master", "sources.machine: must be an https address at a commit"),
        ("{value: example1, source: machine}", "example1", "facts.chip: must be {value"),
        ("  chip: {value: example1, source: machine}\n", "", "facts.chip: is missing"),
        ("title: Example 4K\n", "", "must have `title`"),
        ("title: Example 4K", "title: x\nowner: somebody", "unknown: owner"),
        ("tuners: unknown", "Tuners: unknown", "facts.Tuners: is not a name"),
        ("facts:", "facts: [", "cannot be read"),
        ("tuners: unknown", "address: unknown", "facts.address: belongs in devices.yaml"),
        ("tuners: unknown", "windows.night: unknown", "facts.windows.night: belongs in"),
    ],
)
def test_a_mistake_is_named(folder, old, new, message):
    write(folder, old=old, new=new)

    with pytest.raises(ModelError) as error:
        read_models()
    assert f"models/example4k.yaml: {message}" in str(error.value)


@pytest.mark.parametrize(
    ("name", "good", "bad", "message"),
    [
        ("tuner.kinds", "[satellite, cable, antenna]", "[DVB-S2]", "one or more of satellite"),
        ("tuner.kinds", "[cable]", "cable", "must be a list"),
        ("tuner.kinds", "[cable]", "[]", "must be a list"),
        ("tuner.kinds", "[cable]", "[cable, cable]", "must be a list"),
        ("diseqc", '["1.0", "1.1", "1.2", usals]', "[1.0]", 'one or more of "1.0"'),
        ("multiboot.slots", "4", "-1", "a whole number"),
        ("multiboot.slots", "0", "true", "a whole number"),
        ("power.deep-standby", "true", "1", "true or false"),
        ("power.wake-on-lan", "false", '"no"', "true or false"),
    ],
)
def test_facts_with_a_fixed_form(folder, name, good, bad, message):
    write(folder, old="tuners: unknown", new=f"{name}: {{value: {good}, source: machine}}")
    assert name in read_models()["example4k"].facts

    read_models.cache_clear()
    write(folder, old="tuners: unknown", new=f"{name}: {{value: {bad}, source: machine}}")
    with pytest.raises(ModelError, match=f"facts.{re.escape(name)}: must be .*") as error:
        read_models()
    assert message in str(error.value)

    read_models.cache_clear()
    write(folder, old="tuners: unknown", new=f"{name}: unknown")
    assert name in read_models()["example4k"].unknown


def examples(page):
    """Return the examples in YAML of a page, read."""
    text = (ROOT / "docs" / page).read_text(encoding="utf-8")
    return [yaml.safe_load(part) for part in re.findall(r"^```yaml\n(.*?)^```", text, re.S | re.M)]


def test_the_model_in_the_documentation_can_be_read(folder):
    (example,) = [part for part in examples("compat.md") if "facts" in part]
    (folder / "example4k.yaml").write_text(yaml.safe_dump(example), encoding="utf-8")

    model = read_models()["example4k"]
    assert set(models.CHECKED) <= {*model.facts, *model.unknown}


def test_the_device_in_the_documentation_fits_its_model():
    (example,) = [
        part for part in examples("compat.md") if "own-receiver" in part.get("devices", ())
    ]
    (device,) = parse_config(example).devices
    own = ReceiverPlace(device)

    assert device.model in read_models()
    assert own.has(Need.parse("model.multiboot=kexec"))  # from the model
    assert own.has(Need.parse("tuners>=2"))  # from devices.yaml
    assert own.has(Need.parse("signal.satellite=19.2E"))


def test_the_documentation_names_every_fact_with_a_fixed_form():
    text = (ROOT / "docs/compat.md").read_text(encoding="utf-8")

    assert [name for name in models.CHECKED if f"\n| `{name}` |" not in text] == []


# Choosing


def test_a_test_asks_for_tuners_slots_diseqc_and_power():
    places = [place("mutant", "mutant51"), place("duo", "vuduo4k")]
    asked = ("model.tuner.kinds=satellite", "model.diseqc=1.2", "model.multiboot.slots>=3")

    assert chosen(places, *asked, "model.power.deep-standby") == "duo"


def test_the_cards_in_a_device_win_from_the_model():
    own = place("mine", "vuzero4k", properties={"model.tuner.kinds": ["antenna"]})

    assert own.has(Need.parse("model.tuner.kinds=antenna"))
    assert not own.has(Need.parse("model.tuner.kinds=satellite"))


def test_a_comparable_model_is_chosen_by_its_family():
    places = [place("solo", "vusolo4k"), place("ax", "ax51")]

    assert chosen(places, "model.family=mutant51") == "ax"


def test_the_same_model_goes_before_a_comparable_one():
    places = [place("ax", "ax51"), place("mutant", "mutant51")]

    assert chosen(places, "model.family=mutant51", prefer=["model=mutant51"]) == "mutant"


def test_the_same_brand_is_not_enough():
    with pytest.raises(NoPlace, match="does not offer model.family=vuultimo4k"):
        chosen([place("solo", "vusolo4k")], "model.family=vuultimo4k")


def test_devices_yaml_wins_from_the_model():
    changed = place("solo", "vusolo4k", properties={"model.ci": False})

    assert not changed.has(Need.parse("model.ci"))
    assert place("solo", "vusolo4k").has(Need.parse("model.ci"))


@pytest.mark.parametrize("model", [None, "somebody's own name"])
def test_a_model_without_a_file_still_works(model):
    assert not [name for name in place("one", model).offered if name.startswith("model.")]
