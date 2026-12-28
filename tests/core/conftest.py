# SPDX-License-Identifier: GPL-2.0-or-later
"""A project with the fake places installed, as a package of somebody else."""

import json
import re
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest


class Farm:
    """Runs pytest in a project of its own and shows what came out."""

    def __init__(self, pytester):
        self.pytester = pytester
        self.path = pytester.path
        self.devices_yaml = {}
        pytester.syspathinsert(Path(__file__).parent)
        info = pytester.mkdir("site") / "fake_place-1.0.dist-info"
        info.mkdir()
        (info / "METADATA").write_text("Metadata-Version: 2.1\nName: fake-place\nVersion: 1.0\n")
        (info / "entry_points.txt").write_text(
            "[dvb_testfarm.places]\nfake = fake_place:FakePlace\ntv = fake_place:FakeReceiver\n"
        )
        pytester.syspathinsert(info.parent)
        monkeypatch = pytester._monkeypatch
        path = f"{info.parent}:{Path(__file__).parent}"
        monkeypatch.setenv("PYTHONPATH", path)
        self.setenv = monkeypatch.setenv

    def device(self, name, kind="fake", script=None, settings=None, **fields):
        settings = {"journal": str(self.path / "journal.txt"), **(settings or {})}
        if script:
            settings["script"] = json.dumps(script)
        self.devices_yaml[name] = {"kind": kind, "settings": settings, **fields}
        # JSON is also YAML.
        (self.path / "devices.yaml").write_text(
            json.dumps({"enable": ["fake", "tv"], "devices": self.devices_yaml})
        )

    def run(self, test, *options):
        self.pytester.makepyfile("import pytest\n" + test)
        return self.pytester.runpytest_subprocess("--junitxml=junit.xml", *options)

    @property
    def journal(self):
        path = self.path / "journal.txt"
        return path.read_text().splitlines() if path.exists() else []

    @property
    def cases(self):
        """The test cases in the JUnit XML: (outcome, tags, properties, message)."""
        cases = {}
        for case in ElementTree.parse(self.path / "junit.xml").iter("testcase"):
            found = {
                prop.get("name").removeprefix("dut."): prop.get("value")
                for prop in case.iter("property")
            }
            tags = [child for child in case if child.tag in ("failure", "error", "skipped")]
            cases[re.sub("^test_", "", case.get("name"))] = Case(found, tags)
        return cases


class Case:
    def __init__(self, properties, tags):
        self.properties = properties
        self.outcome = properties.get("outcome")
        self.reason = properties.get("reason", "")
        self.tags = [tag.tag for tag in tags]
        self.message = " ".join(tag.get("message", "") for tag in tags)


@pytest.fixture
def farm(pytester):
    return Farm(pytester)
