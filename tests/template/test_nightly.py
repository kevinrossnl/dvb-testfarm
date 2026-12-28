# SPDX-License-Identifier: GPL-2.0-or-later
"""Rounds over several receivers in the template: off, and the same on both platforms."""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from dvb_testfarm.config import load_config
from dvb_testfarm.schedule import read_plan

TEMPLATE = Path(__file__).resolve().parents[2] / "template"
PLATFORMS = (".github", ".forgejo")
ROUND_SH = """\
#!/bin/sh
printf '%s\\n' "$@" >"$SEEN"
exit "$CODE"
"""


def text_of(platform, name="nightly"):
    return (TEMPLATE / platform / f"workflows/{name}.yml").read_text(encoding="utf-8")


def workflow(platform, name="nightly"):
    return yaml.safe_load(text_of(platform, name))


def job(platform, name="nightly"):
    (only,) = workflow(platform, name)["jobs"].values()
    return only


def step(platform, name):
    return next(step for step in job(platform)["steps"] if step.get("name") == name)


def run(platform, tmp_path, code=0, **environment):
    """Do the step with the rounds; return its exit code and what round.sh was asked."""
    (tmp_path / "round.sh").write_text(ROUND_SH)
    (tmp_path / "round.sh").chmod(0o755)
    names = dict.fromkeys(("EVENT", "ROUND", "OPTIONS", "LABEL"), "")
    seen = tmp_path / "seen"
    done = subprocess.run(
        ["sh", "-e", "-c", step(platform, "Rounds")["run"]],
        cwd=tmp_path,
        env={"PATH": os.environ["PATH"], "SEEN": str(seen), "CODE": str(code), **names}
        | environment,
        capture_output=True,
        text=True,
    )
    return done.returncode, seen.read_text().splitlines()


@pytest.mark.parametrize("platform", PLATFORMS)
def test_nothing_starts_by_itself(platform):
    assert set(workflow(platform)[True]) == {"workflow_dispatch"}  # YAML reads `on` as true


@pytest.mark.parametrize("platform", PLATFORMS)
def test_the_timer_in_the_comment_can_be_switched_on(platform):
    text = re.sub(r"^  # (?=schedule:|  - cron:)", "  ", text_of(platform), flags=re.M)
    (timer,) = yaml.safe_load(text)[True]["schedule"]
    assert re.fullmatch(r"\d+ \d+,\d+ \* \* \*", timer["cron"])


def test_the_plan_is_empty_and_its_example_is_off(tmp_path):
    path = TEMPLATE / "rounds.yaml"
    assert read_plan(path).rounds == ()
    text = path.read_text(encoding="utf-8").replace("rounds: {}", "rounds:")
    (tmp_path / "rounds.yaml").write_text(re.sub(r"^  # (?=\s*[\w-]+:)", "  ", text, flags=re.M))
    (one,) = read_plan(tmp_path / "rounds.yaml").rounds
    assert not one.schedule.enabled
    config = re.sub(
        r"^  # (?=\s*[\w-]+:)", "  ", (TEMPLATE / "devices.yaml").read_text("utf-8"), flags=re.M
    )
    (tmp_path / "devices.yaml").write_text(config)
    names = {device.name for device in load_config(tmp_path / "devices.yaml").devices}
    assert set(one.devices) <= names


@pytest.mark.parametrize("platform", PLATFORMS)
def test_by_hand(platform, tmp_path):
    asked = {"EVENT": "workflow_dispatch", "ROUND": "every-night"}
    assert run(platform, tmp_path, **asked) == (0, ["nightly", "run", "every-night"])
    _, seen = run(platform, tmp_path, OPTIONS="-k menus", **asked)
    assert seen == ["nightly", "run", "every-night", "--", "-k", "menus"]


@pytest.mark.parametrize("platform", PLATFORMS)
def test_by_the_timer(platform, tmp_path):
    _, seen = run(platform, tmp_path, EVENT="schedule", LABEL="receivers")
    assert seen == ["nightly", "due", "--runner", "receivers"]


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize(("code", "result"), [(0, 0), (1, 1), (2, 2), (75, 0)])
def test_a_busy_receiver_is_no_failure(platform, code, result, tmp_path):
    assert run(platform, tmp_path, code, EVENT="schedule", LABEL="a")[0] == result


@pytest.mark.parametrize("platform", PLATFORMS)
def test_it_is_as_careful_as_a_round_on_one_receiver(platform):
    ours, other = workflow(platform), workflow(platform, "receiver")
    assert ours["concurrency"] == other["concurrency"]  # never at the same time
    for name in ("runs-on", "timeout-minutes", "container"):
        assert job(platform).get(name) == job(platform, "receiver").get(name)
    theirs = {str(step) for step in job(platform, "receiver")["steps"]}
    different = [step["name"] for step in job(platform)["steps"] if str(step) not in theirs]
    assert different == {".github": ["Rounds"], ".forgejo": ["Tools", "Rounds"]}[platform]
    commands = "".join(step.get("run", "") for step in job(platform)["steps"])
    assert "${{" not in commands  # the text would become part of the script
    assert "pull_request" not in text_of(platform)


def test_the_container_knows_the_time_zones():
    """Without them a round has no moment to start."""
    assert "tzdata" in step(".forgejo", "Tools")["run"]


def test_both_platforms_do_the_same():
    assert step(".github", "Rounds") == step(".forgejo", "Rounds")
