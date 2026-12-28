# SPDX-License-Identifier: GPL-2.0-or-later
"""The list of devices, made from devices.yaml, without anything private."""

import subprocess
import sys
from pathlib import Path

import pytest

from dvb_testfarm.config import parse_config
from dvb_testfarm.inventory import main, table

ROOT = Path(__file__).resolve().parents[2]
# Invented, and in parts, so that the privacy check does not find them in this file.
WORD = "sandcastle"
ADDRESS = ".".join(["192", "168", "7", "31"])
DEVICES = {
    f"{WORD}-tv": {
        "kind": "receiver",
        "model": "vusolo4k",
        "address": ADDRESS,
        "role": "free",
        "impact": "disruptive",
        "labels": [WORD],
        "properties": {"tuners": 2, "signal.satellite": ["19.2E", "28.2E"], "my.room": WORD},
        "settings": {
            "key_file": f"/home/{WORD}/key",
            "power_plug": "home-assistant",
            "power_url": f"http://{WORD}.example.net",
        },
    },
    "second": {"kind": "receiver", "model": "my-own-model", "address": "tv.example.net"},
    "desk": {"kind": "pc"},
}


@pytest.fixture
def config():
    return parse_config({"devices": DEVICES})


def rows(text):
    return [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in text.splitlines()
        if line.startswith("|") and "---" not in line
    ]


def test_every_device_has_a_line(config):
    head, solo, second, desk = rows(table(config))

    assert head == [
        *("Device", "Kind", "Model", "Tuners", "Signal"),
        *("Multiboot", "Power", "Use", "Most impact"),
    ]
    assert solo == [
        *("1", "receiver", "Vu+ Solo 4K", "2 (satellite, cable)", "satellite 19.2E, 28.2E"),
        *("kexec, 3 slots", "plug", "free", "disruptive"),
    ]
    # Nothing is made up about a model without a file. A receiver counts as in use.
    assert second == [
        *("2", "receiver", "my-own-model", "not known", "not known"),
        *("not known", "no plug", "in use", "safe"),
    ]
    assert desk[:3] == ["3", "pc", ""]


def test_nothing_private_is_in_it(config):
    text = table(config)

    for private in (WORD, ADDRESS, "key", "home-assistant", "example.net", "second"):
        assert private not in text, private


def test_names_only_when_asked(config):
    text = table(config, names=True)

    assert f"| {WORD}-tv |" in text
    assert ADDRESS not in text


def test_a_vertical_bar_does_not_break_the_table():
    config = parse_config({"devices": {"a": {"kind": "pc", "model": "x|y"}}})

    assert r"x\|y" in table(config)


def test_the_command(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text("devices:\n  desk: {kind: pc}\n")

    done = subprocess.run(
        [sys.executable, "-m", "dvb_testfarm.inventory", f"--dut-config={path}"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "| 1 | pc |" in done.stdout


def test_a_mistake_in_the_file(tmp_path, capsys):
    path = tmp_path / "devices.yaml"
    path.write_text(f"devices: {WORD}\n")

    assert main([f"--dut-config={path}"]) == 2
    error = capsys.readouterr().err
    assert "devices" in error
    assert WORD not in error


def test_the_page_explains_it():
    assert "python -m dvb_testfarm.inventory" in (ROOT / "docs/inventory.md").read_text()
