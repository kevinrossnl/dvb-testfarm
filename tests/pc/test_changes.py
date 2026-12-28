# SPDX-License-Identifier: GPL-2.0-or-later
"""Which build fits a commit, and which files are placed on it."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "docker/pc/changes.py"
START = {
    "lib/python/skin.py": "old skin",
    "lib/python/Components/config.py": "old config",
    "lib/python/enigma_py_patcher.py": "patcher",
    "lib/python/Plugins/SystemPlugins/vps/src_py/plugin.py": "old vps",
    "lib/python/Components/Makefile.am": "install",
    "lib/python/Plugins/Extensions/Example/plugin.png": "picture",
    "lib/base/console.cpp": "old c++",
    "data/setup.xml": "menus",
    "po/nl.po": "words",
    "README.md": "read me",
}


class Source:
    """A repository like that of enigma2, and a copy of it that may be behind."""

    def __init__(self, path):
        self.path = path
        self.origin = path / "origin"
        self.origin.mkdir()
        self.git("init", "--quiet", "--initial-branch=master")
        self.git("config", "uploadpack.allowAnySHA1InWant", "true")
        self.first = self.commit(START)
        self.copy = path / "copy"
        self.clone()

    def git(self, *command):
        identity = ["-c", "user.name=example", "-c", "user.email=example@example.com"]
        command = ["git", "-C", str(self.origin), *identity, "-c", "commit.gpgsign=false", *command]
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()

    def clone(self):
        subprocess.run(
            ["git", "clone", "--quiet", "--no-checkout", self.origin, self.copy], check=True
        )

    def commit(self, files):
        for name, content in files.items():
            path = self.origin / name
            if content is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message=example")
        return self.git("rev-parse", "HEAD")

    def diff(self, files):
        """Return the diff of a change that is not in the repository."""
        before = self.git("rev-parse", "HEAD")
        after = self.commit(files)
        self.git("reset", "--quiet", "--hard", before)
        return self.git("diff", before, after) + "\n"

    def ask(self, revision, *builds, diff=None):
        output, change = self.path / "out", self.path / "change"
        change.mkdir(exist_ok=True)
        if diff is not None:
            (change / "change.diff").write_text(diff)
        done = subprocess.run(
            [sys.executable, "-I", SCRIPT, self.copy, output, change, revision, *builds],
            capture_output=True,
            text=True,
        )
        if done.returncode:
            return done.stderr
        files = output / "files"
        placed = {
            str(path.relative_to(files)): path.read_text()
            for path in files.rglob("*")
            if path.is_file()
        }
        return json.loads((output / "version.json").read_text()), placed


@pytest.fixture
def source(tmp_path):
    return Source(tmp_path)


def test_only_changed_python_is_placed(source):
    commit = source.commit({"lib/python/skin.py": "new skin"})

    version, placed = source.ask(commit, source.first)

    assert placed == {"skin.py": "new skin"}
    assert version == {
        "commit": commit,
        "build": source.first,
        "python": {"skin.py": "M"},
        "left_out": [],
        "needs_build": [],
    }


def test_everything_between_the_build_and_the_commit_counts(source):
    source.commit({"lib/python/skin.py": "second", "lib/python/Components/config.py": "second"})
    commit = source.commit({"lib/python/skin.py": "third"})

    _, placed = source.ask(commit, source.first)

    assert placed == {"skin.py": "third", "Components/config.py": "second"}


def test_commit_before_the_build(source):
    build = source.commit({"lib/python/skin.py": "new", "lib/python/Tools/New.py": "new"})

    version, placed = source.ask(f"{build}^", build)

    assert version["commit"] == source.first
    assert version["python"] == {"skin.py": "M", "Tools/New.py": "D"}
    assert placed == {"skin.py": "old skin"}


def test_added_removed_and_renamed(source):
    commit = source.commit(
        {
            "lib/python/skin.py": None,
            "lib/python/Tools/Skin.py": "old skin",
            "lib/python/Tools/Näw.py": "odd name",
        }
    )

    version, placed = source.ask(commit, source.first)

    assert version["python"] == {"skin.py": "D", "Tools/Skin.py": "A", "Tools/Näw.py": "A"}
    assert placed == {"Tools/Skin.py": "old skin", "Tools/Näw.py": "odd name"}


def test_python_that_is_installed_elsewhere(source):
    commit = source.commit({"lib/python/Plugins/SystemPlugins/vps/src_py/plugin.py": "new vps"})

    _, placed = source.ask(commit, source.first)

    assert placed == {"Plugins/SystemPlugins/vps/plugin.py": "new vps"}


@pytest.mark.parametrize(
    "path",
    [
        "lib/base/console.cpp",
        "lib/python/enigma_py_patcher.py",
        "lib/python/Components/Makefile.am",
        "lib/python/Plugins/Extensions/Example/plugin.png",
        "data/setup.xml",
        "tools/new.py",
        "a-new-file",
    ],
)
def test_what_needs_a_build(source, path):
    commit = source.commit({path: "new", "lib/python/skin.py": "new"})

    version, placed = source.ask(commit, source.first)

    assert version["needs_build"] == [path]
    assert placed == {}


def test_a_later_commit_is_refused_too(source):
    """The C++ of the build must fit, not only the commit itself."""
    source.commit({"lib/base/console.cpp": "new"})
    commit = source.commit({"lib/python/skin.py": "new"})

    version, _ = source.ask(commit, source.first)

    assert version["needs_build"] == ["lib/base/console.cpp"]


def test_c_plus_plus_that_was_put_back(source):
    source.commit({"lib/base/console.cpp": "new"})
    commit = source.commit({"lib/base/console.cpp": START["lib/base/console.cpp"]})

    version, _ = source.ask(commit, source.first)

    assert version["needs_build"] == []


def test_what_does_not_matter_is_listed(source):
    commit = source.commit({"po/nl.po": "new", "README.md": "new", "doc/NEW": "new"})

    version, _ = source.ask(commit, source.first)

    assert version["left_out"] == ["README.md", "doc/NEW", "po/nl.po"]
    assert version["needs_build"] == []


def test_the_build_that_fits_best(source):
    second = source.commit({"lib/base/console.cpp": "new"})
    third = source.commit({"lib/python/skin.py": "new"})
    commit = source.commit({"lib/python/Components/config.py": "new"})

    version, placed = source.ask(commit, source.first, second, third)

    assert version["build"] == third
    assert placed == {"Components/config.py": "new"}


def test_new_commits_are_fetched(source):
    commit = source.commit({"lib/python/skin.py": "new"})
    version, _ = source.ask(commit[:10], source.first)
    assert version["commit"] == commit

    # Not on a branch, such as the commit of a pull request.
    loose = source.commit({"lib/python/skin.py": "loose"})
    source.git("reset", "--quiet", "--hard", commit)
    version, _ = source.ask(loose, source.first)
    assert version["commit"] == loose


def test_unknown_commits(source):
    assert "there is no commit 0123456" in source.ask("0123456", source.first)
    assert "has no ^" in source.ask(f"{source.first}^", source.first)


def test_parent_of_a_merge_is_the_branch_it_went_into(source):
    source.git("checkout", "--quiet", "-b", "side")
    source.commit({"lib/python/skin.py": "side"})
    source.git("checkout", "--quiet", "master")
    parent = source.commit({"lib/python/Components/config.py": "new"})
    source.git("merge", "--quiet", "--no-edit", "side")

    version, _ = source.ask(source.git("rev-parse", "HEAD") + "^", source.first)

    assert version["commit"] == parent


def test_a_diff_with_only_python(source):
    diff = source.diff({"lib/python/skin.py": "new skin", "lib/python/Tools/New.py": "new"})

    version, placed = source.ask(source.first, source.first, diff=diff)

    assert version["commit"] == version["build"] == source.first
    assert version["python"] == {"skin.py": "M", "Tools/New.py": "A"}
    assert placed == {"skin.py": "new skin", "Tools/New.py": "new"}
    assert not (source.path / "out/index").exists()


def test_a_diff_with_c_plus_plus(source):
    diff = source.diff({"lib/base/console.cpp": "new c++", "lib/python/skin.py": "new skin"})

    version, _ = source.ask(source.first, source.first, diff=diff)

    assert version["needs_build"] == ["lib/base/console.cpp"]


def test_a_diff_of_a_translation_is_not_left_out(source):
    """For a commit it is, but here it can be all that the change is about."""
    diff = source.diff({"po/nl.po": "other words", "README.md": "new"})

    version, _ = source.ask(source.first, source.first, diff=diff)

    assert version["needs_build"] == ["po/nl.po"]
    assert version["left_out"] == ["README.md"]


def test_a_diff_that_does_not_fit(source):
    diff = source.diff({"lib/python/skin.py": "new skin"})
    commit = source.commit({"lib/python/skin.py": "something else"})

    version, placed = source.ask(commit, source.first, diff=diff)

    assert version["commit"] == commit
    assert "lib/python/skin.py" in version["does_not_fit"]
    assert "build" not in version
    assert placed == {}


def test_a_text_that_is_not_a_diff(source):
    version, _ = source.ask(source.first, source.first, diff="this is not a diff\n")

    assert "does_not_fit" in version
