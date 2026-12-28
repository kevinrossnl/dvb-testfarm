# SPDX-License-Identifier: GPL-2.0-or-later
"""Read the folder `models`, with one file for every model.

The name of the file is the name of the model: what enigma2 calls `machinebuild`.
Every fact has a value and the source it comes from, or it is `unknown`. A fact
never says anything about one device: that belongs in devices.yaml.
"""

import functools
import re
import sysconfig
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import yaml

from ..config import DEVICE_FIELDS, Loader
from ..needs import PROPERTY

UNKNOWN = "unknown"
FAMILY = ("chip", "drivers")  # models that agree in these are comparable
PREFIX = "model."
MODEL_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
# A page at a commit, so that it still says the same later.
SOURCE = re.compile(r"https://\S+/[0-9a-f]{40}/\S+")
START_FILE = re.compile(r"STARTUP\w*")


def some_of(*choices):
    """Return a check for a list with one or more of these texts, each of them once."""
    shown = ", ".join(f'"{choice}"' if choice[0].isdigit() else choice for choice in choices)

    def fits(value):
        # First the type: 1.0 without quotes is a number, and has no place in a set of texts.
        texts = isinstance(value, list) and all(isinstance(part, str) for part in value)
        return bool(texts and value) and len(set(value)) == len(value) and set(value) <= {*choices}

    return fits, f"must be a list with one or more of {shown}"


def whole_number(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


# Facts with a fixed form, so that one word means the same for every model. Other facts are
# free. docs/compat.md explains these.
YES_OR_NO = (lambda value: isinstance(value, bool), "must be true or false")
CHECKED = {
    "tuner.kinds": some_of("satellite", "cable", "antenna"),  # the words of `signal.`
    "multiboot.slots": (whole_number, "must be a whole number, 0 or more"),
    "diseqc": some_of("1.0", "1.1", "1.2", "usals"),
    "power.deep-standby": YES_OR_NO,
    "power.wake-on-lan": YES_OR_NO,
}


class ModelError(pytest.UsageError):
    """A file in the folder `models` is not right."""


@dataclass(frozen=True)
class Model:
    name: str
    title: str
    facts: dict  # only what is known
    unknown: tuple = ()
    sources: dict = field(default_factory=dict)  # the address for every fact
    start_files: dict = field(default_factory=dict)  # the text by name

    @property
    def family(self):
        """What makes models comparable; None as long as a part of it is unknown."""
        parts = tuple(self.facts.get(name) for name in FAMILY)
        return None if None in parts else parts


def models_folder():
    """Return the folder: in a clone, or where pip put it."""
    clone = Path(__file__).resolve().parents[3] / "models"
    if clone.is_dir():
        return clone
    return Path(sysconfig.get_path("data")) / "share/dvb-testfarm/models"


@functools.cache
def read_models(folder=None):
    """Return all models by name."""
    folder = Path(folder or models_folder())
    return {path.stem: read_model(path) for path in sorted(folder.glob("*.yaml"))}


def read_model(path):
    def wrong(message):
        return ModelError(f"models/{path.name}: {message}")

    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader)  # a SafeLoader
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise wrong(f"cannot be read: {error}") from None
    if not MODEL_NAME.fullmatch(path.stem):
        raise wrong("the name has lower case letters, digits, - and _ only")
    if not isinstance(data, dict) or not {"title", "sources", "facts"} <= set(data):
        raise wrong("must have `title`, `sources` and `facts`")
    if more := set(data) - {"title", "sources", "facts", "start_files"}:
        raise wrong(f"unknown: {', '.join(map(str, more))}")
    for name in ("sources", "facts"):
        if not isinstance(data[name], dict):
            raise wrong(f"`{name}` must be a mapping")
    for name, address in data["sources"].items():
        if not isinstance(address, str) or not SOURCE.fullmatch(address):
            raise wrong(f"sources.{name}: must be an https address at a commit of 40 characters")

    def source(where, part):
        name = part.get("source")
        if name not in data["sources"]:
            raise wrong(f"{where}: its source is not in `sources`")
        return data["sources"][name]

    facts, unknown, sources = {}, [], {}
    for name, part in data["facts"].items():
        where = f"facts.{name}"
        if not isinstance(name, str) or not PROPERTY.fullmatch(name) or name == "family":
            raise wrong(f"{where}: is not a name like chip or storage.root")
        if name.partition(".")[0] in DEVICE_FIELDS:
            raise wrong(f"{where}: belongs in devices.yaml, because it is about one device")
        if part == UNKNOWN:
            unknown.append(name)
            continue
        if not isinstance(part, dict) or set(part) != {"value", "source"}:
            raise wrong(f"{where}: must be {{value: ..., source: ...}} or {UNKNOWN}")
        value = part["value"]
        for one in value if isinstance(value, list) else [value]:
            if not isinstance(one, (str, int, float)):
                raise wrong(f"{where}: must be text, a number, true or false, or a list of those")
        fits, message = CHECKED.get(name, (None, ""))
        if fits and not fits(value):
            raise wrong(f"{where}: {message}")
        facts[name], sources[name] = value, source(where, part)
    if missing := [name for name in FAMILY if name not in facts and name not in unknown]:
        raise wrong(f"facts.{missing[0]}: is missing; `{UNKNOWN}` is allowed")

    start = data.get("start_files")
    files = {}
    if start is not None:
        if not isinstance(start, dict) or set(start) != {"source", "files"}:
            raise wrong("start_files: must have `source` and `files`")
        files = start["files"]
        if not isinstance(files, dict) or not all(
            isinstance(name, str) and START_FILE.fullmatch(name) and isinstance(text, str)
            for name, text in files.items()
        ):
            raise wrong("start_files.files: must be texts with names like STARTUP_1")
        sources["start_files"] = source("start_files", start)
    return Model(path.stem, str(data["title"]), facts, tuple(unknown), sources, files)


def comparable(model, models=None):
    """Return the names of the models with the same chip and drivers, itself first."""
    models = read_models() if models is None else models
    if model.family is None:
        return [model.name]
    others = [one.name for one in models.values() if one.family == model.family]
    return [model.name, *(name for name in others if name != model.name)]


def model_properties(name):
    """Return what a place with this model offers. Nothing for a model without a file."""
    models = read_models() if name else {}
    if name not in models:
        return {}
    model = models[name]
    facts = {PREFIX + fact: value for fact, value in model.facts.items()}
    return {**facts, PREFIX + "family": comparable(model, models)}
