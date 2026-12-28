# SPDX-License-Identifier: GPL-2.0-or-later
"""List the devices of devices.yaml, as a table in Markdown.

Usage: python -m dvb_testfarm.inventory [--dut-config FILE] [--names]

The list is made from devices.yaml and the folder `models`, so it cannot get out of date by
itself. It contacts no device. Names of devices are left out unless you ask for them;
addresses, labels, settings and properties of your own always are.
"""

import argparse
import sys

import pytest

from .compat.models import PREFIX, model_properties, read_models
from .config import load_config
from .places.base import load_kinds

HEAD = (
    *("Device", "Kind", "Model", "Tuners", "Signal"),
    *("Multiboot", "Power", "Use", "Most impact"),
)
SIGNALS = ("satellite", "cable", "antenna")
UNKNOWN = "not known"


def listed(value):
    return ", ".join(map(str, value)) if isinstance(value, (list, tuple)) else str(value)


def tuners(offered):
    count, kinds = offered.get("tuners"), offered.get(f"{PREFIX}tuner.kinds")
    if count is None:
        return f"{UNKNOWN} ({listed(kinds)})" if kinds else UNKNOWN
    return f"{count} ({listed(kinds)})" if kinds else str(count)


def signal(offered):
    found = []
    for name in SIGNALS:
        value = offered.get(f"signal.{name}")
        if value:
            found.append(name if value is True else f"{name} {listed(value)}")
    return "; ".join(found) or UNKNOWN


def multiboot(offered):
    kind, slots = (offered.get(PREFIX + name) for name in ("multiboot", "multiboot.slots"))
    if kind is None:
        return UNKNOWN
    if not kind:
        return "no"
    return f"{'yes' if kind is True else kind}{f', {slots} slots' if slots else ''}"


def row(number, device, receiver, names):
    models = read_models()
    offered = {**model_properties(device.model), **device.properties}
    plug = any(name.startswith("power_") for name in device.settings)
    return (
        device.name if names else str(number),
        device.kind,
        models[device.model].title if device.model in models else device.model or "",
        tuners(offered) if receiver else "",
        signal(offered) if receiver else "",
        multiboot(offered) if receiver else "",
        ("plug" if plug else "no plug") if receiver else "",
        "in use" if device.role == "in-use" or (receiver and device.role is None) else "free",
        device.impact.text,
    )


def table(config, names=False):
    """Return the table for a configuration."""
    rows = [HEAD, ["---"] * len(HEAD)]
    kinds = load_kinds(config)
    rows += [
        row(number, device, kinds[device.kind].receiver, names)
        for number, device in enumerate(config.devices, 1)
    ]
    return "".join(
        "| " + " | ".join(cell.replace("|", r"\|") for cell in cells) + " |\n" for cells in rows
    )


def main(arguments=None):
    parser = argparse.ArgumentParser(
        prog="python -m dvb_testfarm.inventory",
        description="List the devices of devices.yaml, as a table in Markdown.",
    )
    parser.add_argument("--dut-config", default="devices.yaml", metavar="FILE")
    parser.add_argument("--names", action="store_true", help="show the names of the devices")
    given = parser.parse_args(arguments)
    try:
        print(table(load_config(given.dut_config), given.names), end="")
    except pytest.UsageError as error:
        print(error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
