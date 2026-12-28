# SPDX-License-Identifier: GPL-2.0-or-later
"""A service and a place of somebody else, and what they may count on."""

import inspect
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dvb_testfarm import containers
from dvb_testfarm.outcome import NoResult
from dvb_testfarm.services import OwnService, Services

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples/own_place"
GUIDE = (ROOT / "docs/your-place.md").read_text(encoding="utf-8")

# Somebody else has code with these. Adding something with a default is fine; do not take
# anything away and do not change the order.
NAMES = {
    "Container": ["name", "run_id"],
    "Container.start": ["self", "image", "command", "options", "files", "folder"],
    "Container.expect": ["self", "count", "limit", "what"],
    "Container.send": ["self", "line"],
    "Container.execute": ["self", "command", "timeout", "input"],
    "Container.printed": ["self"],
    "Container.remove": ["self"],
    "build": ["name", "recipe", "target", "arguments"],
    "docker": ["command", "limit", "options"],
    "trouble": ["detail", "repeat"],
}


def test_the_names_that_stay():
    assert containers.__all__ == ["Container", "build", "docker", "trouble"]
    found = {}
    for name in NAMES:
        thing = containers
        for part in name.split("."):
            thing = getattr(thing, part)
        found[name] = list(inspect.signature(thing).parameters)
    assert {name: found[name][: len(kept)] for name, kept in NAMES.items()} == NAMES
    assert isinstance(containers.Container.alive, property)
    assert isinstance(containers.trouble("why"), NoResult)


def test_every_name_is_explained():
    methods = [name.partition(".")[2] for name in NAMES if "." in name]
    for name in [*containers.__all__, *methods, "alive"]:
        assert re.search(rf"\| `[^`|]*\b{name}\b", GUIDE), name


def test_the_example_is_in_the_text():
    blocks = re.findall(r"```\w+\n(.*?)```", GUIDE, re.DOTALL)
    for name in (
        *("pyproject.toml", "devices.yaml", "greeter_place.py"),
        *("tests/test_greeter.py", "tests/camera/Dockerfile"),
    ):
        text = (EXAMPLE / name).read_text(encoding="utf-8")
        assert re.sub(r"\A# SPDX.*\n", "", text) in blocks, name


# The image of a recipe


def test_an_image_belongs_to_all_files_of_its_recipe(docker, tmp_path):
    recipe = tmp_path / "recipe"
    (recipe / "a/b").mkdir(parents=True)
    (recipe / "Dockerfile").write_text("FROM scratch\n")
    names = [containers.build("example", recipe)]
    assert re.fullmatch(r"example:recipe-[0-9a-f]{12}", names[0])

    (recipe / "a/b/file").write_text("one")
    names.append(containers.build("example", recipe))
    (recipe / "a/b/file").rename(recipe / "a/file")
    names.append(containers.build("example", recipe))
    (recipe / "a/file").chmod(0o755)
    names.append(containers.build("example", recipe))
    assert len(set(names)) == 4

    (recipe / "a/__pycache__").mkdir()
    (recipe / "a/__pycache__/x.pyc").write_bytes(b"x")
    assert containers.build("example", str(recipe)) == names[-1]


# A service of your own


@pytest.fixture
def camera(tmp_path):
    folder = tmp_path / "Camera"
    folder.mkdir()
    (folder / "Dockerfile").write_text("FROM scratch\n")
    return OwnService(folder, port=8080, rights=("SETUID",))


@pytest.fixture
def farm(docker):
    farm = Services("example")
    yield farm
    farm.stop()


def test_a_folder_with_a_dockerfile(farm, docker, camera):
    docker.answer(config={"Entrypoint": ["/bin/camera"], "Cmd": ["--port", "8080"]})

    service = farm.start(camera, files={"a.jpg": b"picture"}, colour="blue")

    assert service.url == "http://127.0.0.1:49152"
    (create,) = docker.calls("create")
    assert re.search(
        r"--name=example-camera-\w+ .*--cap-add=SETUID --entrypoint=sh example", create
    )
    assert create.endswith(" /opt/dvb-testfarm/control.sh 8080 /bin/camera --port 8080")
    (container,) = docker.containers
    inside = container / "opt/dvb-testfarm"
    assert (inside / "files/a.jpg").read_bytes() == b"picture"
    assert (inside / "options.json").read_text() == '{"colour": "blue"}'
    assert (inside / "control.sh").exists()
    with service.away("silent"):
        assert service.away_as == "silent"


def test_a_dockerfile_that_starts_nothing(farm, docker, camera):
    docker.answer(config={"Cmd": None})

    with pytest.raises(NoResult, match="has no CMD"):
        farm.start(camera)
    assert docker.containers == []


def test_control_only_works_in_a_container(tmp_path):
    """It ends every process it can see."""
    script = tmp_path / "control.sh"
    shutil.copy(ROOT / "docker/services/control.sh", script)

    done = subprocess.run(
        ["sh", script, "1", "true"], input="down\n", capture_output=True, text=True
    )

    assert (done.returncode, done.stdout) == (1, "control.sh belongs in a container\n")


# With the real Docker


def has_docker():
    if os.environ.get("CI") or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


@pytest.fixture
def real():
    if not has_docker():
        pytest.skip("needs Docker")
    farm = Services("dvb-testfarm-own")
    yield farm
    farm.stop()


PROGRAMS = {
    "busybox": "FROM busybox:1.36\nCMD httpd -f -p 8080 -h /opt/dvb-testfarm/files",
    # Another shell, another user, and a shell around the program.
    "debian": "FROM python:3.13-slim\nUSER nobody\n"
    "CMD cd /opt/dvb-testfarm/files && python3 -m http.server 8080; true",
}


@pytest.mark.parametrize("name", PROGRAMS)
def test_going_away_and_coming_back(real, tmp_path, name):
    (tmp_path / "Dockerfile").write_text(PROGRAMS[name])
    service = real.start(OwnService(tmp_path, port=8080), files={"a": b"text"})

    def get():
        from urllib.request import urlopen

        with urlopen(f"{service.url}/a", timeout=2) as answer:
            return answer.read()

    assert get() == b"text"
    for how in ("refused", "silent", "refused"):
        with service.away(how):
            with pytest.raises(OSError):
                get()
            assert service.container.execute(["echo", "x"]).stdout == b"x\n"
        assert get() == b"text"


@pytest.mark.parametrize(
    "command, message",
    [
        ("echo no such camera; exit 3", "ended with code 3: no such camera"),
        ("exec sleep 60", "does not listen on its port"),
    ],
)
def test_a_program_that_does_not_start(real, tmp_path, command, message):
    (tmp_path / "Dockerfile").write_text(f"FROM busybox:1.36\nCMD {command}\n")
    with pytest.raises(NoResult, match=message):
        real.start(OwnService(tmp_path, port=8080))
