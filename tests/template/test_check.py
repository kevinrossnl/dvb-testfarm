# SPDX-License-Identifier: GPL-2.0-or-later
"""python -m dvb_testfarm.check: right or wrong per part, what to do, and no secrets."""

import json
import subprocess

import pytest

from dvb_testfarm import check
from dvb_testfarm.places.base import Place

SECRET = "hunter2-value"
DOCKER = """\
case "$1 $2" in
  "version --format") echo "{versions}" ;;
  "buildx version") exit {buildx} ;;
  "images -q") echo "{image}" ;;
esac
"""


@pytest.fixture
def project(tmp_path, monkeypatch, capsys):
    """An empty folder with a docker that only pretends; it returns a function to check it."""
    (tmp_path / "bin").mkdir()
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"), prepend=":")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    (tmp_path / "gitconfig").write_text("[user]\nname = a\nemail = a@example.com\n")
    monkeypatch.setattr(check, "installed", lambda: "v1")

    class Project:
        folder = root

        def docker(self, script):
            path = tmp_path / "bin/docker"
            path.write_text(f"#!/bin/sh\n{script}\n")
            path.chmod(0o755)

        def devices(self, **devices):
            (root / "devices.yaml").write_text(json.dumps({"devices": devices}))

        def git(self, *command):
            subprocess.run(["git", *command], cwd=root, check=True, capture_output=True)

        def check(self, *options):
            code = check.main(list(options))
            text = capsys.readouterr().out
            assert SECRET not in text
            return code, text

    project = Project()
    project.docker(DOCKER.format(versions="29.1.0 29.1.0", buildx=0, image="0123abc"))
    project.devices(desk={"kind": "pc"})
    return project


def test_everything_right(project):
    code, text = project.check()

    assert code == 0, text
    assert "ok     desk (pc): Docker 29.1.0 answers" in text
    assert text.endswith("\nready\n")


@pytest.mark.parametrize(
    ("script", "message", "todo"),
    [
        ("echo 'Cannot connect to the Docker daemon' >&2; exit 1", "does not answer", "start"),
        ("echo 'permission denied: docker.sock' >&2; exit 1", "does not answer", "group docker"),
        (DOCKER.format(versions="20.10.1 29.1.0", buildx=0, image=""), "client of Docker is", "23"),
        (DOCKER.format(versions="29.1.0 29.1.0", buildx=1, image=""), "no buildx", "docker-buildx"),
    ],
    ids=["stopped", "denied", "old", "no buildx"],
)
def test_docker_that_cannot_be_used(project, script, message, todo):
    project.docker(script)

    code, text = project.check()

    assert code == 1
    wrong, advice = text[text.index("WRONG") :].splitlines()[:2]
    assert message in wrong and todo in advice


def test_without_docker(project, monkeypatch):
    (project.folder.parent / "bin/docker").unlink()
    monkeypatch.setenv("PATH", str(project.folder.parent / "bin"))

    code, text = project.check()

    assert code == 1
    assert "the command docker was not found" in text


def test_a_build_that_takes_long_is_announced(project):
    project.docker(DOCKER.format(versions="29.1.0 29.1.0", buildx=0, image=""))

    code, text = project.check()

    assert code == 0
    assert "note   desk (pc): enigma2 is built for 0 of 1 commits" in text


def test_a_wrong_device_does_not_hide_the_next(project):
    project.devices(first={"kind": "pc", "settings": {"colour": SECRET}}, second={"kind": "pc"})

    code, text = project.check()

    assert code == 1
    assert "WRONG  first (pc): " in text and "settings.colour: unknown setting" in text
    assert "ok     second (pc)" in text


def test_a_mistake_in_the_file_never_shows_the_value(project):
    project.devices(desk={"kind": "pc", "settings": {"password": SECRET}})

    code, text = project.check()

    assert code == 1
    assert "devices.desk.settings.password: looks like a secret" in text


def test_no_devices(project):
    (project.folder / "devices.yaml").unlink()

    code, text = project.check()

    assert code == 1
    assert "WRONG  devices.yaml: there is no such file here" in text


def test_a_device_that_is_not_there(project):
    code, text = project.check("--dut", "other")

    assert code == 1
    assert "no device other; known: desk" in text


class Stub(Place):
    """A kind of place of somebody else, with a secret and a check of its own."""

    settings = {"password": check.Secret}
    prepare = health = snapshot = restore = compare = release = None

    def check(self):
        yield check.WRONG, f"says {self.device.settings['password'].reveal()}", "do this"


@pytest.fixture
def other_kind(project, monkeypatch):
    monkeypatch.setattr(Stub, "__abstractmethods__", frozenset())
    monkeypatch.setattr(check, "load_kinds", lambda config: {"stub": Stub})
    monkeypatch.setattr(check.HIDDEN, "_texts", [])
    project.devices(it={"kind": "stub", "settings": {"password": {"secret": "IT_PASSWORD"}}})


def test_a_secret_without_a_value_is_named(project, other_kind):
    code, text = project.check()

    assert code == 1
    assert "WRONG  it (stub): no value for the secret IT_PASSWORD" in text


def test_a_secret_is_hidden_in_what_a_place_says(project, other_kind, monkeypatch):
    monkeypatch.setenv("IT_PASSWORD", SECRET)

    code, text = project.check()

    assert code == 1
    assert "WRONG  it (stub): says ***\n       -> do this" in text


@pytest.mark.parametrize(
    ("line", "code", "message"),
    [
        (
            "dvb-testfarm @ git+https://example.com/dvb-testfarm.git@v1",
            0,
            "ok     dvb-testfarm: v1",
        ),
        ("dvb-testfarm @ git+https://example.com/dvb-testfarm.git@v2", 1, "asks for v2"),
        ("dvb-testfarm @ git+https://example.com/dvb-testfarm.git", 1, "names no version"),
        (f"dvb-testfarm @ git+https://{SECRET}@example.com/a.git@v1", 1, "holds a login"),
        ("dvb-testfarm==v1", 0, "ok     dvb-testfarm: v1"),
    ],
    ids=["same", "other", "none", "login", "number"],
)
def test_the_version(project, line, code, message):
    (project.folder / "requirements.txt").write_text(f"# a comment\n{line}\n")

    found, text = project.check()

    assert found == code, text
    assert message in text


def test_what_is_not_in_git(project):
    assert "note   git: this folder is not in git" in project.check()[1]

    project.git("init", "-b", "main")
    text = project.check()[1]
    assert "1 files are new or changed" in text and "no remote" in text

    project.git("init", "--bare", "../remote.git")
    project.git("remote", "add", "origin", "../remote.git")
    project.git("add", ".")
    project.git("commit", "-m", "first")
    assert "note   git: 1 commits are not pushed" in project.check()[1]

    project.git("push", "origin", "main")
    assert "ok     git: everything is committed and pushed" in project.check()[1]


def test_a_private_key_in_git(project):
    project.git("init", "-b", "main")
    (project.folder / "login").write_text(f"-----BEGIN OPENSSH PRIVATE KEY-----\n{SECRET}\n")
    project.git("add", ".")
    project.git("commit", "-m", "first")

    code, text = project.check()

    assert code == 1
    assert "WRONG  git: a private key is in git: login" in text
