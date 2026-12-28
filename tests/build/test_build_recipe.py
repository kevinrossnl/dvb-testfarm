# SPDX-License-Identifier: GPL-2.0-or-later
"""The recipes are complete, and everything from outside is pinned."""

import hashlib
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from dvb_testfarm import build
from dvb_testfarm.places import pc

ROOT = Path(__file__).resolve().parents[2]
RECIPES = ROOT / "docker/build"
OWN = sorted(set(build.VARIANTS) - {"openatv"})  # openatv goes on where docker/pc stops


def text(path):
    return (RECIPES / path).read_text(encoding="utf-8")


def test_every_file_is_installed():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    installed = {
        f"{folder.removeprefix('share/dvb-testfarm/')}/{Path(file).name}": file
        for folder, files in project["tool"]["setuptools"]["data-files"].items()
        for file in files
        if folder.startswith("share/dvb-testfarm/docker/build")
    }
    there = [path.relative_to(ROOT).as_posix() for path in RECIPES.rglob("*") if path.is_file()]

    assert installed == {path: path for path in there if "__pycache__" not in path}


@pytest.mark.parametrize("variant", build.VARIANTS)
def test_targets(variant):
    file = text(f"{variant}/Dockerfile")
    if variant == "openatv":
        file = (pc.recipe() / "Dockerfile").read_text(encoding="utf-8") + file
    stages = re.findall(r"^FROM (\S+) AS (\S+)$", file, re.MULTILINE)

    assert {"version", "builder", "runner"} <= {name for _, name in stages}
    assert len(stages) == len({name for _, name in stages})
    known = {"scratch"}
    for image, name in stages:
        assert image in known or re.search(r"@sha256:[0-9a-f]{64}$", image)
        known.add(name)


@pytest.mark.parametrize("variant", OWN)
def test_everything_is_pinned(variant):
    file = text(f"{variant}/Dockerfile")
    for line in file.splitlines():
        if "https://" in line and "git clone" not in line:  # the history itself moves on
            assert re.search(r"\b[0-9a-f]{40}\b|\$(SKIN|SWIG)_COMMIT", line), line
    assert "apt-get install --snapshot" in file
    lines = text(f"{variant}/requirements.txt").splitlines()
    assert all(re.fullmatch(r"#.*|[\w.-]+==[\w.]+", line) for line in lines)
    assert pc.FULL_HASH.fullmatch(build.VARIANTS[variant].default)


def test_same_versions_as_the_place():
    """What the recipes share with docker/pc has the same version there."""
    pinned = (pc.recipe() / "Dockerfile").read_text(encoding="utf-8")
    for variant in OWN:
        for name in ("UBUNTU_DATE", "SKIN_COMMIT", "SWIG_COMMIT"):
            for line in re.findall(rf"^ARG {name}=.+$", text(f"{variant}/Dockerfile"), re.M):
                assert line in pinned


def test_runner_of_openatv_is_like_the_place():
    """All that the stage `pc` puts around a build has to be there as well."""
    place = (pc.recipe() / "Dockerfile").read_text(encoding="utf-8").partition(" AS pc\n")[2]
    runner = text("openatv/Dockerfile").partition(" AS runner\n")[2]
    lines = re.findall(r"^(?:COPY|ENV|CMD|ENTRYPOINT|WORKDIR) .+", place, re.MULTILINE)

    assert len(lines) > 10
    assert [line for line in lines if line not in runner] == ["COPY --from=build /built /"]


def test_same_locales_as_the_place():
    loop = re.compile(r"for locale in .*?done", re.DOTALL)
    wanted = loop.search((pc.recipe() / "Dockerfile").read_text(encoding="utf-8"))[0]

    for variant in OWN:
        assert loop.search(text(f"{variant}/Dockerfile"))[0] == wanted


def test_every_way_of_drawing_is_known():
    script = text("compile.sh")
    drawings = {drawing for variant in build.VARIANTS.values() for drawing in variant.drawings}

    assert set(re.findall(r"^  (\w+)\) options=", script, re.MULTILINE)) == drawings


@pytest.mark.parametrize("variant", OWN)
def test_checksum(variant):
    """enigma2 calculates it over everything before that line."""
    content, _, found = text(f"{variant}/enigma.info").partition("checksum=")

    assert found.strip() == hashlib.md5(content.encode()).hexdigest()


def test_skin_for_openvix(tmp_path):
    (tmp_path / "skin_openatv.xml").write_text('<menu keys="a, b" size="1"/>\n<menu key="c"/>\n')
    (tmp_path / "skin_base.xml").write_text(
        '<color name="ScrollbarBorder" color="#1" />\n<color name="Other" color="#2" />\n'
    )
    command = [sys.executable, RECIPES / "openvix/adapt_skin.py", tmp_path]

    assert subprocess.run(command).returncode == 0
    assert (tmp_path / "skin_openatv.xml").read_text() == (
        '<menu key="a" size="1"/><menu key="b" size="1"/>\n<menu key="c"/>\n'
    )
    assert (tmp_path / "skin_base.xml").read_text() == '<color name="Other" color="#2" />\n'
    # Another version of the skin, that this does not fit, has to be noticed.
    again = subprocess.run(command, capture_output=True, text=True)
    assert "nothing to change" in again.stderr


def test_files_for_openvix(tmp_path):
    here = tmp_path / "here"
    here.mkdir()
    for path in (RECIPES / "openvix/place.py", RECIPES / "openvix/RcModel.py"):
        (here / path.name).write_bytes(path.read_bytes())
    (here / "place_files.py").write_bytes((pc.recipe() / "place.py").read_bytes())
    components = tmp_path / "usr/lib/enigma2/python/Components"
    components.mkdir(parents=True)
    info = components / "SystemInfo.py"
    info.write_text('a = fileReadLine("/proc/stb/info/chipset").lower()\n')
    command = [sys.executable, here / "place.py", tmp_path / "version", tmp_path]

    for _ in range(2):  # the second time there is nothing left to do
        assert subprocess.run(command).returncode == 0
        assert info.read_text() == 'a = fileReadLine("/proc/stb/info/chipset", "").lower()\n'
    assert "RcModel" in (components / "RcModel.py").read_text()


@pytest.mark.parametrize("variant", ["openatv", "openvix"])
def test_same_swig_as_an_image(variant):
    """Ubuntu 24.04 has an old one: what that makes crashes on a name that is not UTF-8."""
    place = (pc.recipe() / "Dockerfile").read_text(encoding="utf-8")
    stages = re.split(r"^FROM ", text(f"{variant}/Dockerfile") + place, flags=re.MULTILINE)
    compiling = [stage for stage in stages if re.match(r"\S+ AS (build|builder)\n", stage)]

    assert len(compiling) == 2
    assert all("COPY --from=swig /swig /\n" in stage for stage in compiling)
