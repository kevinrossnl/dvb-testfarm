# SPDX-License-Identifier: GPL-2.0-or-later
"""Find the systems that are installed. Those of others only when devices.yaml enables them."""

from importlib.metadata import entry_points

from ..config import ConfigError
from .base import GROUP, System

OWN_PACKAGE = "dvb-testfarm"
LONGEST_PROGRAM = 15  # the kernel keeps no more


def entries():
    return list(entry_points(group=GROUP))


def package(entry):
    return getattr(entry.dist, "name", "unknown")


def sort(found=None):
    """Return our own systems and those of others, by name. Nothing is loaded for it."""
    own, others = {}, {}
    for entry in entries() if found is None else found:
        if package(entry) == OWN_PACKAGE:
            own[entry.name] = entry
        else:
            others.setdefault(entry.name, []).append(entry)
    return own, others


def check(config, found=None):
    """Raise ConfigError when a device names a system that may not be used."""
    own, others = sort(found)
    for device in config.devices:
        name, path = device.system, f"devices.{device.name}.system"
        if name is None or name in own:
            continue
        if name not in others:
            raise ConfigError(path, f"unknown system; known: {', '.join(sorted(own))}")
        if name not in config.enable:
            raise ConfigError(
                path,
                f"comes from the package {package(others[name][0])};"
                f" allow it with `enable: [{name}]`",
            )
        if len(others[name]) > 1:
            raise ConfigError(path, "is offered by more than one package")


def load(name, found=None):
    """Return the system with this name. `check` says first whether that is allowed."""
    own, others = sort(found)
    entry = own.get(name) or others.get(name, [None])[0]
    if entry is None:
        raise ConfigError("", f"the system {name} is not installed; run pip install again")
    kind, about = entry.load(), f"the system {name} of the package {package(entry)}"
    if not isinstance(kind, type) or not issubclass(kind, System):
        raise ConfigError("", f"{about} is not a System")
    for field in ("name", "program", "start", "stop"):
        if not getattr(kind, field):
            raise ConfigError("", f"{about} must have `{field}`")
    if kind.name != name:
        raise ConfigError("", f"{about} calls itself {kind.name}")
    if len(kind.program) > LONGEST_PROGRAM:
        raise ConfigError("", f"{about}: `program` has at most {LONGEST_PROGRAM} characters")
    return kind()


def of_kind(kind):
    """Return the system that this kind of place of ours always runs, or None."""
    for name in sort()[0]:
        system = load(name)
        if kind in system.kinds:
            return system
    return None
