# SPDX-License-Identifier: GPL-2.0-or-later
"""The recipe is complete, and everything from outside is pinned."""

import re
import tomllib
from pathlib import Path

from dvb_testfarm.places import pc

ROOT = Path(__file__).resolve().parents[2]
RECIPE = ROOT / "docker/pc"
DOCKERFILE = (RECIPE / "Dockerfile").read_text(encoding="utf-8")


def test_every_file_is_installed():
    """Somebody who installs the package without a clone needs them as well."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    installed = {
        f"{folder}/{Path(file).name}".removeprefix("share/dvb-testfarm/"): file
        for folder, files in project["tool"]["setuptools"]["data-files"].items()
        for file in files
        if folder.startswith("share/dvb-testfarm/docker/pc")
    }
    there = [path.relative_to(ROOT).as_posix() for path in RECIPE.rglob("*") if path.is_file()]

    assert installed == {path: path for path in there}
    assert {path.name for path in pc.recipe().iterdir()} == {path.name for path in RECIPE.iterdir()}


def test_everything_is_pinned():
    stages = {"environment", "source", "changes", "runtime", "swig", "build", "scratch"}
    for image in re.findall(r"^FROM (\S+)", DOCKERFILE, re.MULTILINE):
        assert image in stages or re.search(r"@sha256:[0-9a-f]{64}$", image)
    environment = re.search(r"^FROM (\S+) AS environment$", DOCKERFILE, re.MULTILINE)[0]
    for folder in pc.plugins().values():
        plugin = (folder / "Dockerfile").read_text(encoding="utf-8")
        assert environment in plugin  # the Python of the plugin is that of enigma2
        if "git clone" in plugin:
            assert re.search(r"^ARG REVISION=[0-9a-f]{40}$", plugin, re.MULTILINE)
        for image in re.findall(r"^FROM (\S+)", plugin, re.MULTILINE):
            assert image in environment or f" AS {image}\n" in plugin or image == "scratch"
    assert re.search(r"^ARG SKIN_COMMIT=[0-9a-f]{40}$", DOCKERFILE, re.MULTILINE)
    assert re.search(r"^ARG SWIG_COMMIT=[0-9a-f]{40}$", DOCKERFILE, re.MULTILINE)
    assert re.search(r"^ARG UBUNTU_DATE=\d{8}T\d{6}Z$", DOCKERFILE, re.MULTILINE)
    assert pc.FULL_HASH.fullmatch(pc.DEFAULT_BUILD)
    requirements = (RECIPE / "requirements.txt").read_text(encoding="utf-8").splitlines()
    assert all(re.fullmatch(r"#.*|[\w.-]+==[\w.]+", line) for line in requirements)


def test_every_setting_is_explained():
    text = (ROOT / "docs/pc.md").read_text(encoding="utf-8")

    assert [name for name in pc.PcPlace.settings if f"\n| `{name}` |" not in text] == []
