# SPDX-License-Identifier: GPL-2.0-or-later
"""The template: complete, the same on both platforms, and a round from git alone."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from dvb_testfarm.config import load_config
from dvb_testfarm.places.base import build_places, load_kinds
from dvb_testfarm.places.pc import FULL_HASH
from dvb_testfarm.secrets import SecretStore

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "template"
GUIDE = (ROOT / "docs/setup.md").read_text(encoding="utf-8")
WORKFLOWS = {
    name: (TEMPLATE / name / "workflows/tests.yml").read_text(encoding="utf-8")
    for name in (".github", ".forgejo")
}
NAME = re.compile(r"(?:secrets|vars)\.(\w+)")
KEY = "-----BEGIN KEY-----\nof the user\n-----END KEY-----"


# What is in it


def test_the_devices_can_be_used():
    config = load_config(TEMPLATE / "devices.yaml")
    (desk,) = build_places(config, load_kinds(config), SecretStore({}))
    ours = load_config(ROOT / "replays/devices.yaml").devices[0].settings["builds"]

    assert all(FULL_HASH.fullmatch(build) for build in desk.builds)
    assert set(desk.builds) <= set(ours)


def test_the_receiver_in_the_comment_can_be_used(tmp_path):
    text = (TEMPLATE / "devices.yaml").read_text(encoding="utf-8")
    text = re.sub(r"^  # (?=\s*[\w-]+:)", "  ", text, flags=re.MULTILINE)
    (tmp_path / "devices.yaml").write_text(text)
    config = load_config(tmp_path / "devices.yaml")

    assert [device.name for device in config.devices] == ["desk", "test-receiver"]
    build_places(config, load_kinds(config), SecretStore({}))


@pytest.mark.parametrize("path", sorted((TEMPLATE / "replays").glob("*.py")), ids=lambda p: p.name)
def test_a_replay_is_the_same_as_ours(path):
    assert path.read_text(encoding="utf-8") == (ROOT / "replays" / path.name).read_text(
        encoding="utf-8"
    )


def test_every_file_is_explained():
    readme = (TEMPLATE / "README.md").read_text(encoding="utf-8")
    names = {path.name for path in TEMPLATE.iterdir()} - {
        *("README.md", ".gitignore", "pytest.ini", "out", ".venv", ".pytest_cache"),
    }

    assert [name for name in names if f"`{name}" not in readme] == []


# The workflows


@pytest.mark.parametrize("name", WORKFLOWS)
def test_a_round_starts_by_hand_after_a_push_and_every_night(name):
    triggers = yaml.safe_load(WORKFLOWS[name])[True]  # YAML reads `on` as true

    assert set(triggers) == {"push", "schedule", "workflow_dispatch"}
    assert re.fullmatch(r"\d+ \d+ \* \* \*", triggers["schedule"][0]["cron"])


def test_both_platforms_do_the_same():
    rounds = [
        next(step for step in yaml.safe_load(text)["jobs"]["round"]["steps"] if "env" in step)
        for text in WORKFLOWS.values()
    ]

    assert rounds[0] == rounds[1]
    assert rounds[0]["run"] == "./round.sh $OPTIONS"


@pytest.mark.parametrize("name", WORKFLOWS)
def test_a_workflow_is_locked_down(name):
    text = WORKFLOWS[name]
    actions = re.findall(r"uses:\s*(\S+)", text)

    assert actions
    assert all(re.fullmatch(r"[\w./:-]+@[0-9a-f]{40}", action) for action in actions)
    assert "pull_request" not in text  # somebody else's code would get the secrets
    # Not in a command: the text would become part of the script.
    assert "${{" not in "".join(re.findall(r"run:.*", text))


def test_the_guide_names_every_secret_and_variable():
    names = {name for text in WORKFLOWS.values() for name in NAME.findall(text)}

    assert len(names) == 3
    assert [name for name in names if f"`{name}`" not in GUIDE] == []


def test_the_files_and_options_of_the_guide_exist():
    commands = "\n".join(re.findall(r"^ *```sh\n(.*?)^ *```$", GUIDE, re.MULTILINE | re.DOTALL))
    source = "".join(
        (ROOT / f"src/dvb_testfarm/{name}.py").read_text(encoding="utf-8")
        for name in ("plugin", "check", "unchanged")
    )

    replays = re.findall(r"\breplays/[\w./-]+", commands)
    assert replays and all((TEMPLATE / name).exists() for name in replays)
    options = set(re.findall(r"--dut[a-z-]*", GUIDE))
    assert options and [name for name in options if f'"{name}"' not in source] == []


# One round. python3 is a stand-in that notes what it was asked to do.

PYTHON = """\
#!{python}
import json, os, pathlib, shutil, subprocess, sys
home = pathlib.Path(os.environ["JOURNAL"])
arguments = sys.argv[1:]
if arguments[:2] == ["-m", "venv"]:
    target = pathlib.Path(arguments[2], "bin/python")
    target.parent.mkdir(parents=True)
    shutil.copy(__file__, target)
seen = {{"arguments": arguments, "environment": dict(os.environ)}}
key = pathlib.Path(os.environ["HOME"], ".ssh/testfarm")
if key.exists():
    seen["key"], seen["mode"] = key.read_text(), key.stat().st_mode & 0o777
if "pip" in arguments:
    for host in ("github.com", "example.com"):
        seen[host] = subprocess.run(
            ["git", "credential", "fill"], input=f"protocol=https\\nhost={{host}}\\n\\n",
            capture_output=True, text=True, env={{**os.environ, "GIT_TERMINAL_PROMPT": "0"}},
        ).stdout
with home.open("a") as file:
    file.write(json.dumps(seen) + "\\n")
sys.exit(int(os.environ.get("EXIT_" + arguments[1].rpartition(".")[2].upper(), 0)))
"""


class Clone:
    def __init__(self, tmp_path):
        self.folder = tmp_path / "clone"
        self.home = tmp_path / "home"
        self.journal = tmp_path / "journal"
        self.home.mkdir()
        ignore = shutil.ignore_patterns(".venv", "out", "__pycache__", ".pytest_cache")
        shutil.copytree(TEMPLATE, self.folder, ignore=ignore)
        (tmp_path / "bin").mkdir()
        python = tmp_path / "bin/python3"
        python.write_text(PYTHON.format(python=sys.executable))
        python.chmod(0o755)
        self.environment = {
            "PATH": f"{python.parent}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "JOURNAL": str(self.journal),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_ASKPASS": "true",
        }

    def round(self, *options, **environment):
        """Run round.sh from another folder; return the exit code and what python3 saw."""
        self.journal.write_text("")
        done = subprocess.run(
            [self.folder / "round.sh", *options],
            cwd="/",
            env={**self.environment, **environment},
            capture_output=True,
            text=True,
        )
        assert "of the user" not in done.stdout + done.stderr
        lines = self.journal.read_text().splitlines()
        return done.returncode, [yaml.safe_load(line) for line in lines]


@pytest.fixture
def clone(tmp_path):
    return Clone(tmp_path)


def steps(seen):
    return [entry["arguments"][1] for entry in seen]


def test_a_round_builds_everything_once(clone):
    code, seen = clone.round("-k", "menus")

    assert code == 0
    assert steps(seen) == ["venv", "pip", "dvb_testfarm.check", "pytest"]
    assert seen[-1]["arguments"] == ["-m", "pytest", "-k", "menus"]
    assert steps(clone.round()[1]) == ["dvb_testfarm.check", "pytest"]


def test_rounds_over_several_devices(clone):
    code, seen = clone.round("nightly", "run", "every-night", EXIT_NIGHTLY="75")

    assert code == 75
    assert seen[-1]["arguments"] == ["-m", "dvb_testfarm.nightly", "run", "every-night"]


def test_another_version_gives_a_new_environment(clone):
    clone.round()
    (clone.folder / ".venv/old").touch()
    path = clone.folder / "requirements.txt"
    path.write_text(re.sub(r"@v[\d.]+$", "@v9", path.read_text(), flags=re.MULTILINE))

    assert steps(clone.round()[1])[:2] == ["venv", "pip"]
    assert not (clone.folder / ".venv/old").exists()


def test_an_installation_that_failed_is_done_again(clone):
    assert clone.round(EXIT_PIP="1")[0] == 1
    assert steps(clone.round()[1])[:2] == ["venv", "pip"]


def test_the_outcome_is_that_of_pytest(clone):
    assert clone.round(EXIT_CHECK="1")[0] == 0
    assert clone.round(EXIT_PYTEST="1")[0] == 1


def test_no_login_is_needed_to_install(clone):
    """Whoever clones the template has no rights in dvb-testfarm, and needs none."""
    _, seen = clone.round()

    assert not [name for name in seen[1]["environment"] if name.startswith("GIT_CONFIG_COUNT")]
    files = [path for path in TEMPLATE.rglob("*") if path.is_file()]
    text = GUIDE + "".join(path.read_text(encoding="utf-8") for path in files)
    assert "DVB_TESTFARM_TOKEN" not in text
    assert "dvb-testfarm is private" not in text and "dvb-testfarm itself is private" not in text


@pytest.mark.parametrize("code", [0, 1])
def test_the_login_key_is_there_during_the_round_only(clone, code):
    _, seen = clone.round(TESTFARM_SSH_KEY=KEY, EXIT_PYTEST=str(code))

    assert (seen[-1]["key"], seen[-1]["mode"]) == (KEY + "\n", 0o600)
    assert "TESTFARM_SSH_KEY" not in seen[-1]["environment"]
    assert (clone.home / ".ssh/testfarm-known-hosts").exists()
    assert not (clone.home / ".ssh/testfarm").exists()


def test_a_key_of_the_user_stays(clone):
    (clone.home / ".ssh").mkdir()
    (clone.home / ".ssh/testfarm").write_text("mine")

    _, seen = clone.round(TESTFARM_SSH_KEY=KEY)

    assert seen[-1]["key"] == "mine"
    assert (clone.home / ".ssh/testfarm").read_text() == "mine"


def test_the_template_asks_for_this_version():
    """The template must install the version that is public now, not an older tag.

    At publication this version gets a git tag; the template points at it. A test so
    the two cannot drift: an older tag would miss the fixes since then.
    """
    import tomllib

    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    asked = (TEMPLATE / "requirements.txt").read_text()
    match = re.search(r"@v(\d+\.\d+\.\d+)\b", asked)

    assert match, "requirements.txt must pin a version tag like @v1.2.3"
    assert match[1] == version, f"template asks v{match[1]}, package is {version}"
