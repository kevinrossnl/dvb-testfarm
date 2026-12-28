# SPDX-License-Identifier: GPL-2.0-or-later
"""Rules for the automatic check on GitHub."""

import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github/workflows").glob("*.y*ml"))


def test_there_is_a_workflow():
    assert WORKFLOWS


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_workflow_is_locked_down(workflow):
    text = workflow.read_text(encoding="utf-8")
    actions = re.findall(r"uses:\s*(\S+)", text)

    assert actions
    assert all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action) for action in actions)
    assert re.search(r"^permissions:\n  contents: read\n\n", text, re.MULTILINE)
    assert text.count("permissions:") == 1
    assert "secrets." not in text
    assert "pull_request_target" not in text


def test_whole_history_is_fetched_for_the_privacy_check():
    (workflow,) = [path for path in WORKFLOWS if "privacy_check.py" in path.read_text()]

    assert "fetch-depth: 0" in workflow.read_text()


def test_the_security_page_says_where_to_report():
    """In a place that only the maintainer sees, and without an address of a person."""
    text = (ROOT / "SECURITY.md").read_text(encoding="utf-8")

    assert "Report a vulnerability" in text and "do not open an issue" in text
    assert "@" not in text
    assert "(SECURITY.md)" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_the_guide_for_contributors_runs_the_tests_as_the_check_does():
    """With Docker they build enigma2 for an hour, and nobody expects that."""
    (workflow,) = [path for path in WORKFLOWS if "pytest" in path.read_text()]
    text = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")

    assert "pytest -n auto" in workflow.read_text()
    assert "\nCI=1 pytest -n auto\n" in text


def test_the_parts_of_the_check_are_all_tests_together(tmp_path):
    """One part alone took nearly all the time that a job may have."""
    (workflow,) = [path for path in WORKFLOWS if "pytest" in path.read_text()]
    job = yaml.safe_load(workflow.read_text())["jobs"]["tests"]
    (step,) = [step for step in job["steps"] if "pytest" in step.get("run", "")]
    (tmp_path / "python").write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    (tmp_path / "python").chmod(0o755)
    asked = {}
    for part in job["strategy"]["matrix"]["part"]:
        env = {"PATH": f"{tmp_path}:/usr/bin:/bin", "PART": part}
        env["RECEIVERS"] = step["env"]["RECEIVERS"]
        done = subprocess.run(["sh", "-ec", step["run"]], env=env, capture_output=True, text=True)
        asked[part] = done.stdout.split()[4:]

    receivers, other = asked["receivers"], asked["other"]
    assert receivers and all((ROOT / folder).is_dir() for folder in receivers)
    assert other == ["tests", *(f"--ignore={folder}" for folder in receivers)]
