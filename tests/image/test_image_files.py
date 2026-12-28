# SPDX-License-Identifier: GPL-2.0-or-later
"""What docker/image holds: the recipe, the files of a commit and their place."""

import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from dvb_testfarm.places import image, pc

ROOT = Path(__file__).resolve().parents[2]
RECIPE = ROOT / "docker/image"
DOCKERFILE = (RECIPE / "Dockerfile").read_text(encoding="utf-8")
DOCS = (ROOT / "docs/images.md").read_text(encoding="utf-8")


def test_every_file_is_installed():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    files = project["tool"]["setuptools"]["data-files"]["share/dvb-testfarm/docker/image"]

    assert sorted(files) == sorted(f"docker/image/{path.name}" for path in RECIPE.iterdir())


def test_images_from_outside_are_pinned():
    stages = set(re.findall(r" AS (\w+)$", DOCKERFILE, re.MULTILINE)) | {"${BASE}", "scratch"}
    stages |= {"gles-${GLES}", "gles-none", "gles-mesa", "pretend-tuner", "files-only"}
    for name in re.findall(r"^FROM (?:--platform=\S+ )?(\S+)", DOCKERFILE, re.MULTILINE):
        assert name in stages or re.search(r"@sha256:[0-9a-f]{64}$", name)


def test_what_comes_from_the_recipe_for_the_pc_counts_for_the_name():
    """Otherwise a change there would not make a new image."""
    source = Path(image.__file__).read_text(encoding="utf-8")
    for name in re.findall(r"^COPY --from=pc (\S+)", DOCKERFILE, re.MULTILINE):
        assert (pc.recipe() / name).exists()
        assert f'"{name}"' in source


def test_every_setting_and_reason_is_explained():
    assert [name for name in image.ImagePlace.settings if f"\n| `{name}` |" not in DOCS] == []
    assert [name for name in image.ABSENT if f"`{name}`" not in DOCS] == []


# commit.py


@pytest.fixture
def source(tmp_path):
    """A repository with three commits; the last changes nothing that matters here."""
    path = tmp_path / "source"
    path.mkdir()

    def git(*command):
        identity = ["-c", "user.name=example", "-c", "user.email=example@example.com"]
        command = ["git", "-C", str(path), *identity, "-c", "commit.gpgsign=false", *command]
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()

    def commit(files):
        for name, content in files.items():
            file = path / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.unlink() if content is None else file.write_text(content)
        git("add", "--all")
        git("commit", "--quiet", "--message=example")
        return git("rev-parse", "HEAD")

    git("init", "--quiet", "--initial-branch=master")
    commit({f"lib/python/{name}.py": "1" for name in ("Old", "Gone", "Other")})
    first = commit({"lib/python/Other.py": "2"})
    second = commit(
        {
            "lib/python/Old.py": "3",
            "lib/python/New.py": "3",
            "lib/python/Gone.py": None,
            "tests/test_old.py": "3",
        }
    )
    commit({"lib/python/Old.py": "4", "lib/base/file.cpp": "4"})
    return path, first, second


def collect(source, tmp_path, revision):
    output = tmp_path / "out"
    paths = {"PYTHONPATH": str(ROOT / "docker/pc"), "PYTHONDONTWRITEBYTECODE": "1"}
    environment = {**os.environ, **paths}
    subprocess.run(
        [sys.executable, RECIPE / "commit.py", source, output, revision],
        check=True,
        env=environment,
    )
    files = output / "files"
    return json.loads((output / "version.json").read_text()), {
        str(path.relative_to(files)): path.read_text() for path in files.rglob("*.py")
    }


def test_files_after_a_commit(source, tmp_path):
    path, _, second = source

    found, files = collect(path, tmp_path, second[:10])

    assert found == {
        "commit": second,
        "python": {"Gone.py": "D", "New.py": "M", "Old.py": "M"},
        "left_out": ["tests/test_old.py"],
        "needs_build": [],
    }
    assert files == {"New.py": "3", "Old.py": "3"}


def test_the_same_files_before_that_commit(source, tmp_path):
    path, first, second = source

    found, files = collect(path, tmp_path, f"{second}^")

    assert found["commit"] == first
    assert found["python"] == {"Gone.py": "M", "New.py": "D", "Old.py": "M"}
    assert files == {"Gone.py": "1", "Old.py": "1"}  # Other.py stays that of the image


def test_commit_with_c_plus_plus(source, tmp_path):
    path, _, second = source
    last = subprocess.run(
        ["git", "-C", path, "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()

    assert collect(path, tmp_path, last)[0]["needs_build"] == ["lib/base/file.cpp"]


# place.py


def place(tmp_path, letters, needs_build=()):
    version, python = tmp_path / "version", tmp_path / "root/usr/lib/enigma2/python"
    (python / "__pycache__").mkdir(parents=True)
    for name in ("Old.pyc", "Gone.pyc", "__pycache__/Old.cpython-314.pyc"):
        (python / name).write_text("compiled")
    for name in letters:
        file = version / "files" / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("new")
    (version / "version.json").write_text(
        json.dumps({"python": letters, "needs_build": list(needs_build)})
    )
    script = RECIPE / "place.py"
    subprocess.run([sys.executable, "-I", script, version, tmp_path / "root"], check=True)
    files = {str(path.relative_to(python)) for path in python.rglob("*") if path.is_file()}
    return files, json.loads((version / "skipped.json").read_text())


def test_source_goes_next_to_compiled_python(tmp_path):
    files, skipped = place(tmp_path, {"Old.py": "M", "Gone.py": "D", "Plugins/A/b.py": "M"})

    assert files == {"Old.pyc", "Old.py"}
    assert skipped == ["Plugins/A/b.py"]


def test_nothing_is_placed_when_it_is_not_enough(tmp_path):
    files, _ = place(tmp_path, {"Old.py": "M"}, ["lib/base/file.cpp"])

    assert files == {"Old.pyc", "Gone.pyc", "__pycache__/Old.cpython-314.pyc"}
