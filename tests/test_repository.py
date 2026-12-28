# SPDX-License-Identifier: GPL-2.0-or-later
"""Rules for the automatic check on GitHub."""

import json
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


def check():
    (workflow,) = [path for path in WORKFLOWS if "pytest" in path.read_text()]
    return yaml.safe_load(workflow.read_text())


def test_the_parts_of_the_check_are_all_tests_together():
    """The jobs name every part, and leave no folder out."""
    job = check()["jobs"]["tests"]
    parts = job["strategy"]["matrix"]["part"]
    (step,) = [step for step in job["steps"] if "pytest" in step.get("run", "")]

    assert parts == [f"{number}/{len(parts)}" for number in range(1, len(parts) + 1)]
    assert step["run"] == 'python -m pytest -n auto --dist worksteal --part "$PART" tests'
    assert step["env"] == {"PART": "${{ matrix.part }}"}


@pytest.fixture
def project(pytester):
    """Tests in three folders, with the option of ours."""
    pytester.makeconftest((ROOT / "tests/conftest.py").read_text(encoding="utf-8"))
    for folder in ("one", "two", "new"):
        path = pytester.mkdir(folder) / f"test_{folder}.py"
        path.write_text("".join(f"def test_{number}(): pass\n" for number in range(5)))
    return pytester


@pytest.mark.parametrize("count", [1, 2, 3, 20])
def test_every_test_is_in_one_part(project, count):
    def tests(*options):
        lines = project.runpytest("--collect-only", "-q", *options).outlines
        return [line for line in lines if "::" in line]

    everything = tests()
    parts = [tests("--part", f"{number}/{count}") for number in range(1, count + 1)]

    assert len(everything) == 15
    assert sorted(sum(parts, [])) == sorted(everything)
    assert max(map(len, parts)) - min(map(len, parts)) <= 1


def test_no_part_gets_only_one_kind_of_shell(pytester):
    pytester.makeconftest((ROOT / "tests/conftest.py").read_text(encoding="utf-8"))
    tests = [f"def test_{number}_{kind}(): pass\n" for number in range(8) for kind in ("sh", "bb")]
    pytester.makepyfile("".join(tests))
    for number in range(1, 5):
        lines = pytester.runpytest("--collect-only", "-q", f"--part={number}/4").outlines
        kinds = sorted(line.rpartition("_")[2] for line in lines if "::" in line)
        assert kinds == ["bb", "bb", "sh", "sh"]


@pytest.mark.parametrize("part", ["0/3", "4/3", "1", "1/0", "a/b"])
def test_a_part_that_does_not_exist(project, part):
    result = project.runpytest(f"--part={part}")

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([f"*--part={part}: must be N/M, such as 1/3"])


# Pull requests


def test_one_job_stands_for_all_others():
    """GitHub merges when a job that it asks for was skipped, so this one always runs."""
    jobs = check()["jobs"]
    last = jobs["all"]

    assert set(last["needs"]) == set(jobs) - {"all"}
    assert last["if"] == "always()"
    assert not any(
        "if" in job or "continue-on-error" in job for job in jobs.values() if job != last
    )


@pytest.mark.parametrize(
    ("results", "code"),
    [
        ("success success success", 0),
        ("success failure success", 1),
        ("success success cancelled", 1),
        ("skipped success success", 1),
    ],
)
def test_it_is_red_when_another_is_not_green(results, code):
    (step,) = check()["jobs"]["all"]["steps"]
    env = {"PATH": "/usr/bin:/bin", "RESULTS": results}

    assert subprocess.run(["bash", "-e", "-c", step["run"]], env=env).returncode == code


def test_a_new_push_only_stops_the_check_of_a_pull_request():
    found = check()["concurrency"]

    assert found["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
    assert found["group"].endswith("${{ github.event.pull_request.number || github.run_id }}")


def test_main_asks_for_the_job_that_stands_for_all():
    """With another name it would wait for ever."""
    rules = json.loads((ROOT / ".github/rulesets/main.json").read_text())["rules"]
    (asked,) = [rule["parameters"] for rule in rules if rule["type"] == "required_status_checks"]
    names = [each["context"] for each in asked["required_status_checks"]]

    assert names == [check()["jobs"]["all"]["name"]]


@pytest.mark.parametrize(
    ("name", "target", "where"),
    [("main", "branch", "~DEFAULT_BRANCH"), ("release-tags", "tag", "refs/tags/v*")],
)
def test_nobody_rewrites_what_is_published(name, target, where):
    rules = json.loads((ROOT / f".github/rulesets/{name}.json").read_text())

    assert (rules["target"], rules["enforcement"]) == (target, "active")
    assert rules["conditions"]["ref_name"] == {"include": [where], "exclude": []}
    assert {"deletion", "non_fast_forward"} <= {rule["type"] for rule in rules["rules"]}


def test_an_issue_form_sends_a_security_fault_elsewhere():
    folder = ROOT / ".github/ISSUE_TEMPLATE"
    forms = {path.stem: yaml.safe_load(path.read_text()) for path in folder.glob("*.yml")}
    about = forms.pop("config")

    assert set(forms) == {"fault", "question"}
    assert about["blank_issues_enabled"] is False
    assert about["contact_links"][0]["url"].endswith("/dvb-testfarm/security/advisories/new")
    assert "SECURITY.md" in json.dumps(forms["fault"])
    for form in forms.values():
        ids = [part["id"] for part in form["body"] if "id" in part]
        assert form["name"] and form["description"] and len(set(ids)) == len(ids)
