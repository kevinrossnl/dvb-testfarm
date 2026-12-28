# SPDX-License-Identifier: GPL-2.0-or-later
"""VDR in a container: what it says about a list, and how a test gets it."""

import importlib.util
import re
import socketserver
import threading
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dvb_testfarm.config import parse_config
from dvb_testfarm.needs import Impact, Need, Needs, NoPlace, Wanted, choose
from dvb_testfarm.outcome import NoResult
from dvb_testfarm.places.base import build_places, load_kinds
from dvb_testfarm.secrets import SecretStore
from dvb_testfarm.services.vdr import Loaded, by_country, compare

ROOT = Path(__file__).resolve().parents[2]
RECIPE = ROOT / "docker/services/vdr"
NOON = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def inside():
    """The program in the container."""
    spec = importlib.util.spec_from_file_location("vdr_inside", RECIPE / "vdr.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def places(devices):
    config = parse_config({"devices": devices})
    return build_places(config, load_kinds(config), SecretStore({}))


# Which test gets it


def pick(*needs):
    asked = Needs(tuple(map(Need.parse, needs)), impact=Impact.SAFE)
    return choose(asked, places({"tv": {"kind": "vdr"}}), Wanted(), NOON, {}).device.name


def test_only_a_test_that_names_vdr_gets_it():
    assert pick("system=vdr") == "tv"
    for needs in ((), ("system=enigma2",)):
        with pytest.raises(NoPlace):
            pick(*needs)


# The lists of a country


def test_lists_by_country(tmp_path):
    names = "dvb-c/nl-One.conf dvb-c/de-Two.conf dvb-t/nl-Three.conf"
    others = "dvb-c/auto-Search.conf dvb-s/Astra-19.2E.conf nl-notes.txt SHA256SUMS"
    for name in f"{names} {others}".split():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.touch()

    found = by_country(tmp_path)

    assert list(found) == ["de", "nl"]
    assert found["nl"] == [tmp_path / "dvb-c/nl-One.conf", tmp_path / "dvb-t/nl-Three.conf"]


@pytest.mark.parametrize("name", ["none", "."])
def test_a_folder_without_lists_is_a_mistake(tmp_path, name):
    """Otherwise there are no tests, and the round looks good."""
    with pytest.raises(ValueError, match="no lists of a country"):
        by_country(tmp_path / name)


# What VDR made of a list

ONE = "114 MHz;Example:114000:M64:C:6875:0:0:0:0:1:0:0:0"
SAME = "114 again;Example:114000:M64:C:6875:0:0:0:0:1:0:0:0"
TWO = "122 MHz;Example:122000:M64:C:6875:0:0:0:0:1:0:0:0"
OLD_START = "vdr: [1] VDR version 2.6.9 started\nvdr: [1] ERROR: error in {}, line 1\n"
START = "vdr: [9] VDR version 2.6.9 started\n"
CONF = "/var/lib/vdr/channels.conf"


def test_a_list_that_is_right():
    text = f":Example\n{ONE}\n\n{TWO}\r\n"
    # What an earlier start said does not count.
    log = OLD_START.format(CONF) + START
    assert compare(text, [ONE, TWO], log) == Loaded([ONE, TWO], [], [], [])


def test_a_line_that_vdr_refuses():
    log = START + f"vdr: [9] ERROR: error in {CONF}, line 3\n"
    loaded = compare(f":Example\n{ONE}\nnonsense\n{TWO}\n", [], log)
    assert loaded == Loaded([], ["line 3: nonsense"], left_out=[ONE, TWO], changed=[])


def test_a_line_that_vdr_leaves_out():
    loaded = compare(f"{ONE}\n{SAME}\n{ONE}\n", [ONE], START)
    assert loaded == Loaded([ONE], refused=[], left_out=[SAME, ONE], changed=[])


def test_a_line_that_vdr_writes_in_another_way():
    other = ONE.replace("6875", "6900")
    loaded = compare(f"{ONE}\n", [other], START)
    assert (loaded.left_out, loaded.changed) == ([ONE], [other])


# Asking VDR: SVDRP


@pytest.fixture
def ask(inside, monkeypatch):
    """Ask a VDR that only pretends."""
    replies = {
        "LSTC": "250-1 {}\r\n250 2 {}\r\n".format(ONE, "Zigö:1:M64:C:1:0:0:0:0:1:0:0:0"),
        "NONE": "550 No channels defined\r\n",
        "GONE": "",
    }

    class Vdr(socketserver.StreamRequestHandler):
        def handle(self):
            self.wfile.write(b"220 host SVDRP VideoDiskRecorder 2.6.9; now; UTF-8\r\n")
            while line := self.rfile.readline().decode().strip():
                if line == "QUIT":
                    self.wfile.write(b"221 host closing connection\r\n")
                    return
                if not replies[line]:
                    return
                self.wfile.write(replies[line].encode())

    with socketserver.TCPServer(("127.0.0.1", 0), Vdr) as server:
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        monkeypatch.setattr(inside, "PORT", server.server_address[1])
        yield inside.ask
        server.shutdown()


def test_an_answer_of_more_lines(ask):
    assert ask("LSTC") == [f"1 {ONE}".encode(), "2 Zigö:1:M64:C:1:0:0:0:0:1:0:0:0".encode()]


def test_a_refusal(ask, inside):
    with pytest.raises(inside.Refused, match="550 No channels defined"):
        ask("NONE")


def test_vdr_that_goes_away_halfway(ask):
    with pytest.raises(OSError, match="ended the connection"):
        ask("GONE")


def test_a_command_is_one_line(ask):
    with pytest.raises(ValueError, match="one line"):
        ask("LSTC\r\nDELC 1")


def test_the_program_only_works_in_a_container(inside, capsys, monkeypatch):
    """It ends every VDR it can see."""
    monkeypatch.setattr(inside, "in_container", lambda: False)
    with pytest.raises(SystemExit, match="belongs in a container"):
        inside.main("stop")


# From the start to the end, with a docker that pretends


def prepare(docker):
    (place,) = places({"tv": {"kind": "vdr", "settings": {"name": "example"}}})
    try:
        place.prepare(Needs(), "a test")
        return place, docker.containers
    except BaseException:
        place.release()
        raise


def test_start_and_stop(docker):
    docker.answer(greeting="ready")
    place, running = prepare(docker)

    assert len(running) == 1 and place.health() == []
    (create,) = docker.calls("create")
    assert "--name=example-" in create and "--cap-drop=ALL" in create
    assert "--network=none" in create and "--publish" not in create and "--cap-add" not in create
    assert place.container == running[0].name  # a service can start beside it
    place.release()
    place.close()
    assert docker.containers == [] and place.container is None
    with pytest.raises(NoResult, match="the container is gone"):
        place.run(["true"])


def test_vdr_that_does_not_start(docker):
    docker.answer(greeting="failed: no device")
    with pytest.raises(NoResult, match="VDR did not start: failed: no device"):
        prepare(docker)
    assert docker.containers == []


# What belongs to it


def test_everything_is_installed():
    """Also for whoever installs this without a clone."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    data = project["tool"]["setuptools"]["data-files"]["share/dvb-testfarm/docker/services/vdr"]
    here = [path.relative_to(ROOT).as_posix() for path in RECIPE.iterdir() if path.is_file()]
    assert sorted(data) == sorted(here)


def test_the_guide_has_the_example():
    guide = (ROOT / "docs/vdr.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```\w+\n(.*?)```", guide, re.DOTALL)
    for name in ("devices.yaml", "test_lists.py"):
        text = (ROOT / "examples/vdr" / name).read_text(encoding="utf-8")
        assert re.sub(r"\A# SPDX.*\n", "", text) in blocks, name


def test_the_guide_explains_every_answer():
    guide = (ROOT / "docs/vdr.md").read_text(encoding="utf-8")
    for name in Loaded.__dataclass_fields__:
        assert f"| `{name}` |" in guide, name
