# SPDX-License-Identifier: GPL-2.0-or-later
"""docs/your-system.md names everything of a system, and its examples work."""

import re
from pathlib import Path

import yaml

from dvb_testfarm.config import parse_config
from dvb_testfarm.places.base import Place
from dvb_testfarm.systems import System, registry

DOCS = (Path(__file__).resolve().parents[2] / "docs/your-system.md").read_text(encoding="utf-8")


def examples(language):
    return re.findall(rf"```{language}\n(.*?)```", DOCS, re.DOTALL)


def test_everything_of_a_system_is_explained():
    names = [name for name in vars(System) if not name.startswith("_")]
    assert len(names) > 20
    # In the first column of a table, alone or with others.
    firsts = " ".join(re.findall(r"^\| (`[^|]*) \|", DOCS, re.MULTILINE))
    assert [name for name in names if not re.search(rf"`{name}[`(]", firsts)] == []


def test_the_example_is_a_system():
    (source,) = [text for text in examples("python") if "class Lantern(System)" in text]
    names = {}
    exec(source, names)
    entry = type("Entry", (), {"name": "lantern", "dist": None, "load": lambda _: names["Lantern"]})
    assert registry.load("lantern", [entry()]).name == "lantern"

    (place,) = [text for text in examples("python") if "class LanternPlace" in text]
    exec(place, {**names, "Place": Place})


def test_the_example_of_devices_yaml():
    (text,) = examples("yaml")
    (device,) = parse_config(yaml.safe_load(text)).devices
    assert device.system == "lantern"


def test_the_entry_point():
    (text,) = examples("toml")
    assert f'"{registry.GROUP}"' in text
