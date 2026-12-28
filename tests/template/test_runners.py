# SPDX-License-Identifier: GPL-2.0-or-later
"""Which runner takes which round, and what the runner of the receivers must keep."""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "template"
GUIDE = ROOT / "docs/runners.md"
PLATFORMS = (".github", ".forgejo")
STATE = "/root/.local/state/dvb-testfarm"
SOCKET = "/var/run/docker.sock"
RUNNER = re.compile(r"\$\{\{ vars\.(\w+) \|\| '([\w.-]+)' \}\}")


def text_of(platform, name="receiver"):
    return (TEMPLATE / platform / f"workflows/{name}.yml").read_text(encoding="utf-8")


def workflow(platform, name="receiver"):
    return yaml.safe_load(text_of(platform, name))


def job(platform, name="receiver"):
    (only,) = workflow(platform, name)["jobs"].values()
    return only


def step(platform, name):
    return next(step for step in job(platform)["steps"] if step.get("name") == name)


def run(platform, name, tmp_path, options="", kept=False):
    """Run the commands of a step, with a mountpoint that only pretends."""
    (tmp_path / "mountpoint").write_text(
        f'#!/bin/sh\n[ "$2" = "{tmp_path}/.local/state/dvb-testfarm" ] && exit {int(not kept)}\n'
    )
    (tmp_path / "mountpoint").chmod(0o755)
    return subprocess.run(
        ["sh", "-e", "-c", step(platform, name)["run"]],
        env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "HOME": str(tmp_path),
            "OPTIONS": options,
        },
        capture_output=True,
        text=True,
    )


# Which runner


@pytest.mark.parametrize("platform", PLATFORMS)
def test_every_workflow_takes_its_runner_from_a_variable(platform):
    found = {}
    for path in (TEMPLATE / platform / "workflows").glob("*.yml"):
        for each in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].values():
            chosen = RUNNER.fullmatch(each["runs-on"])
            assert chosen, f"{path.name}: {each['runs-on']}"
            found[path.stem] = chosen[1]

    receivers = "TESTFARM_RECEIVER_RUNNER"
    assert found == {"tests": "TESTFARM_RUNNER", "receiver": receivers, "nightly": receivers}


@pytest.mark.parametrize("platform", PLATFORMS)
def test_without_the_variable_no_runner_takes_the_receivers(platform):
    """The round then waits, and the label it waits for says what to do."""
    assert RUNNER.fullmatch(job(platform)["runs-on"])[2] == "set-TESTFARM_RECEIVER_RUNNER"


# The round on a receiver


@pytest.mark.parametrize("platform", PLATFORMS)
def test_a_receiver_is_used_only_when_somebody_starts_it(platform):
    assert set(workflow(platform)[True]) == {"workflow_dispatch"}  # YAML reads `on` as true


@pytest.mark.parametrize("platform", PLATFORMS)
def test_a_round_on_a_receiver_is_never_cut_off_by_the_next(platform):
    concurrency = workflow(platform)["concurrency"]

    assert concurrency["group"]
    assert concurrency["cancel-in-progress"] is False


@pytest.mark.parametrize("platform", PLATFORMS)
def test_the_receiver_workflow_is_locked_down(platform):
    text = text_of(platform)
    actions = re.findall(r"uses:\s*(\S+)", text)

    assert actions
    assert all(re.fullmatch(r"[\w./:-]+@[0-9a-f]{40}", action) for action in actions)
    assert set(actions) == set(re.findall(r"uses:\s*(\S+)", text_of(platform, "tests")))
    assert "pull_request" not in text  # somebody else's code would get the secrets
    commands = "".join(step.get("run", "") for step in job(platform)["steps"])
    assert "${{" not in commands  # the text would become part of the script


def test_only_what_a_receiver_needs():
    """A test on a receiver needs no Docker, so that runner does not have to give it."""
    assert SOCKET not in text_of(".forgejo")
    assert "docker-cli" not in text_of(".forgejo")


def test_both_platforms_do_the_same_on_a_receiver():
    assert step(".github", "Round") == step(".forgejo", "Round")
    assert step(".github", "Receiver") == step(".forgejo", "Receiver")
    assert job(".github")["env"] == job(".forgejo")["env"]
    assert step(".github", "Round")["run"] == "./round.sh $OPTIONS"


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("options", ["--dut test-receiver", "-k menus --dut=test-receiver"])
def test_a_round_that_names_a_receiver_goes_on(platform, options, tmp_path):
    assert run(platform, "Receiver", tmp_path, options).returncode == 0


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("options", ["", "-k menus", "--dut-impact=reversible"])
def test_a_round_that_names_no_receiver_stops(platform, options, tmp_path):
    """It would run on the pc, and look as if the receiver had been tested."""
    done = run(platform, "Receiver", tmp_path, options)

    assert done.returncode == 1
    assert "TESTFARM_RECEIVER_OPTIONS" in done.stdout


# The folder with the backups


def test_the_folder_with_the_backups_is_kept():
    (volume,) = job(".forgejo")["container"]["volumes"]

    assert volume.partition(":")[2] == STATE


def test_a_runner_that_does_not_keep_the_folder_is_refused(tmp_path):
    """A runner leaves out a volume that it does not allow, and starts the job."""
    done = run(".forgejo", "Kept folder", tmp_path, kept=False)

    assert done.returncode == 1
    assert "valid_volumes" in done.stdout
    assert run(".forgejo", "Kept folder", tmp_path, kept=True).returncode == 0


@pytest.mark.parametrize("platform", PLATFORMS)
def test_nothing_touches_a_receiver_before_these_checks(platform):
    names = [step.get("name") for step in job(platform)["steps"]]
    checks = {"Receiver", "Kept folder"} & set(names)

    assert "Receiver" in checks
    assert all(names.index(name) < names.index("Round") for name in checks)


# The page about it


def configurations():
    """Return the example of a configuration for each runner, by its label."""
    blocks = re.findall(r"^```yaml\n(.*?)^```$", GUIDE.read_text("utf-8"), re.M | re.S)
    found = [yaml.safe_load(block) for block in blocks]
    return {
        each["runner"]["labels"][0].partition(":")[0]: each for each in found if "runner" in each
    }


def test_the_page_names_every_variable_and_secret():
    text = GUIDE.read_text(encoding="utf-8")
    used = "".join(
        text_of(platform, name)
        for platform in PLATFORMS
        for name in ("tests", "receiver", "nightly")
    )
    names = set(re.findall(r"(?:secrets|vars)\.(\w+)", used))

    assert {"TESTFARM_RUNNER", "TESTFARM_RECEIVER_RUNNER", "TESTFARM_RECEIVER_OPTIONS"} <= names
    assert [name for name in names if f"`{name}`" not in text] == []


def test_the_configurations_on_the_page_fit_the_workflows():
    runners = configurations()
    assert set(runners) == {"containers", "receivers"}
    for label, name in (("containers", "tests"), ("receivers", "receiver")):
        asked = [each.partition(":")[0] for each in job(".forgejo", name)["container"]["volumes"]]
        assert runners[label]["container"]["valid_volumes"] == asked
        hours = int(re.fullmatch(r"(\d+)h", runners[label]["runner"]["timeout"])[1])
        assert hours * 60 > job(".forgejo", name)["timeout-minutes"]


def test_one_round_at_a_time_on_the_receivers():
    assert configurations()["receivers"]["runner"]["capacity"] == 1


def test_the_token_of_a_runner_is_not_in_its_configuration():
    """The configuration is something to keep in git; the token is not."""
    (server,) = [
        each["server"]
        for each in map(
            yaml.safe_load,
            re.findall(r"^```yaml\n(.*?)^```$", GUIDE.read_text("utf-8"), re.M | re.S),
        )
        if "server" in each
    ]
    (connection,) = server["connections"].values()

    assert set(connection) == {"url", "uuid", "token_url"}
    assert connection["token_url"].startswith("file:")
