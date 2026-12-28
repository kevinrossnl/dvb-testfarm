# SPDX-License-Identifier: GPL-2.0-or-later
"""Find the plugs that are installed. Those of others only when devices.yaml enables them.

power.py says what a plug does. This part loads nothing of it, so that the core can check
devices.yaml before the first test.
"""

from importlib.metadata import entry_points

from ..config import ConfigError

GROUP = "dvb_testfarm.plugs"  # where another package says which plugs it has
SETTING = "power_plug"
HOME_ASSISTANT = "home-assistant"
OWN = (HOME_ASSISTANT,)  # power.py has them; another package cannot replace them


def others():
    """Return the plugs of other packages by name. Nothing is loaded for it."""
    found = {}
    for entry in entry_points(group=GROUP):
        if entry.name not in OWN:
            found.setdefault(entry.name, []).append(entry)
    return found


def package(entry):
    return getattr(entry.dist, "name", "unknown")


def check(config):
    """Raise ConfigError when a device names a plug that may not be used."""
    installed = others()
    for device in config.devices:
        name, path = device.settings.get(SETTING), f"devices.{device.name}.settings.{SETTING}"
        if not isinstance(name, str) or name in OWN:  # the kind of place checks the type
            continue
        if name not in installed:
            raise ConfigError(path, f"unknown plug; known: {', '.join(OWN)}")
        if name not in config.enable:
            raise ConfigError(
                path,
                f"comes from the package {package(installed[name][0])};"
                f" allow it with `enable: [{name}]`",
            )
        if len(installed[name]) > 1:
            raise ConfigError(path, "is offered by more than one package")
