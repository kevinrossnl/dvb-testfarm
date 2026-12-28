# SPDX-License-Identifier: GPL-2.0-or-later
"""TVHeadend in a container: what it says about a list, and how a test gets it."""

import importlib.util
import json
import re
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dvb_testfarm.config import ConfigError, parse_config
from dvb_testfarm.needs import Impact, Need, Needs, NoPlace, Wanted, choose
from dvb_testfarm.outcome import NoResult
from dvb_testfarm.places.base import build_places, load_kinds
from dvb_testfarm.secrets import SecretStore
from dvb_testfarm.services.tvheadend import Loaded, compare, position_of, read_list

ROOT = Path(__file__).resolve().parents[2]
RECIPE = ROOT / "docker/services/tvheadend"
NOON = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)

SATELLITE = """# 1.0E Example

[CHANNEL]
	DELIVERY_SYSTEM = DVBS2
	FREQUENCY = 11494000
	POLARIZATION = HORIZONTAL
	SYMBOL_RATE = 22000000
	INNER_FEC = 2/3
	MODULATION = PSK/8
	INVERSION = AUTO
"""
STREAM = "	STREAM_ID = 16\n	PLS_CODE = 253312\n	PLS_MODE = 1\n"
CABLE = """[CHANNEL]
	DELIVERY_SYSTEM = DVBC/ANNEX_A
	FREQUENCY = 114000000
	SYMBOL_RATE = 6875000
	INNER_FEC = AUTO
	MODULATION = QAM/64
"""
AERIAL = """[CHANNEL]
	DELIVERY_SYSTEM = DVBT2
	FREQUENCY = 474000000
	BANDWIDTH_HZ = 8000000
	CODE_RATE_HP = AUTO
	CODE_RATE_LP = AUTO
	MODULATION = QAM/256
	TRANSMISSION_MODE = 32K
	GUARD_INTERVAL = 1/8
	HIERARCHY = NONE
	STREAM_ID = 0
"""


@pytest.fixture(scope="module")
def inside():
    """The program in the container."""
    spec = importlib.util.spec_from_file_location("tvheadend_inside", RECIPE / "tvheadend.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def places(settings=None):
    config = parse_config({"devices": {"tv": {"kind": "tvheadend", "settings": settings or {}}}})
    return build_places(config, load_kinds(config), SecretStore({}))


# Which test gets it


def pick(*needs):
    asked = Needs(tuple(map(Need.parse, needs)), impact=Impact.SAFE)
    return choose(asked, places(), Wanted(), NOON, {}).device.name


def test_only_a_test_that_names_tvheadend_gets_it():
    assert pick("system=tvheadend") == "tv"
    for needs in ((), ("system=enigma2",), ("system=vdr",)):
        with pytest.raises(NoPlace):
            pick(*needs)


# Reading a list


def test_a_satellite():
    found = read_list(SATELLITE)
    assert (found.kind, found.refused, found.adjusted) == ("dvbs", [], [])
    (mux,) = found.muxes
    assert mux["delsys"] == "DVB-S2" and mux["frequency"] == 11494000
    assert mux["polarisation"] == "H" and mux["symbolrate"] == 22000000
    assert mux["modulation"] == "PSK/8" and mux["fec"] == "2/3"
    assert (mux["stream_id"], mux["pls_mode"], mux["pls_code"]) == (-1, "ROOT", 1)


def test_a_satellite_with_more_streams_on_one_frequency():
    (mux,) = read_list(SATELLITE + STREAM).muxes
    assert (mux["stream_id"], mux["pls_mode"], mux["pls_code"]) == (16, "GOLD", 253312)


def test_a_modulation_with_another_name():
    """TVHeadend writes 16APSK where libdvbv5 writes APSK/16."""
    (mux,) = read_list(SATELLITE.replace("PSK/8", "APSK/16")).muxes
    assert mux["modulation"] == "16APSK"


def test_cable():
    found = read_list(CABLE)
    assert found.kind == "dvbc"
    (mux,) = found.muxes
    assert mux == {
        "delsys": "DVB-C",
        "frequency": 114000000,
        "symbolrate": 6875000,
        "constellation": "QAM/64",
        "fec": "AUTO",
    }


def test_an_aerial():
    found = read_list(AERIAL)
    assert found.kind == "dvbt"
    (mux,) = found.muxes
    assert mux["delsys"] == "DVB-T2" and mux["bandwidth"] == "8MHz"
    assert mux["transmission_mode"] == "32k" and mux["guard_interval"] == "1/8"
    assert mux["plp_id"] == 0


def test_a_value_that_tvheadend_does_not_have():
    """It would take AUTO without a word, so the answer says it."""
    found = read_list(CABLE.replace("INNER_FEC = AUTO", "INNER_FEC = 6/7"))
    assert found.muxes[0]["fec"] == "AUTO"
    assert found.adjusted == ["line 1: INNER_FEC = 6/7 became AUTO"]


@pytest.mark.parametrize(
    "old, new, problem",
    [
        ("PSK/8", "PSK/9", "line 3: MODULATION = PSK/9"),
        ("DVBS2", "DVBX", "line 3: DELIVERY_SYSTEM = DVBX"),
        ("11494000", "MANY", "line 3: FREQUENCY = MANY"),
        ("	SYMBOL_RATE = 22000000\n", "", "line 3: no SYMBOL_RATE"),
        ("HORIZONTAL", "SIDEWAYS", "line 3: POLARIZATION = SIDEWAYS"),
    ],
)
def test_a_transponder_that_cannot_be_used(old, new, problem):
    """The rest of the list still counts."""
    found = read_list(SATELLITE.replace(old, new) + SATELLITE.partition("\n\n")[2])
    assert found.refused == [problem] and len(found.muxes) == 1


@pytest.mark.parametrize("text", ["", "# nothing\n"])
def test_a_list_without_transponders_is_a_mistake(text):
    """Otherwise everything that is in it is there, and the round looks good."""
    with pytest.raises(ValueError, match="no transponders"):
        read_list(text)


def test_a_file_of_something_else_is_a_mistake():
    with pytest.raises(ValueError, match="line 1"):
        read_list(":Example\n114 MHz;Example:114000\n")


def test_satellite_and_cable_in_one_list_is_a_mistake():
    with pytest.raises(ValueError, match="dvbc, dvbs"):
        read_list(SATELLITE + CABLE)


def test_the_position_in_the_name():
    assert position_of("Example-1A-19.2E") == "19.2E"
    assert position_of("Example-5W") == "5.0W"
    assert position_of("nl-Example") is None


# What TVHeadend made of a list

ONE = {"frequency": 114000000, "symbolrate": 6875000, "fec": "AUTO"}
TWO = {"frequency": 122000000, "symbolrate": 6875000, "fec": "AUTO"}


def test_all_of_it_is_there():
    extra = {"uuid": "1", "scan_state": 0}
    assert compare([ONE, TWO], [TWO | extra, ONE | extra]) == ([TWO, ONE], [], [])


def test_one_is_missing():
    assert compare([ONE, TWO], [ONE]) == ([ONE], [TWO], [])


def test_the_same_one_twice_counts_twice():
    assert compare([ONE, ONE], [ONE]) == ([ONE], [ONE], [])


def test_one_is_written_in_another_way():
    other = ONE | {"fec": "1/2"}
    assert compare([ONE], [other]) == ([other], [ONE], [other])


# The program in the container


def test_the_description_of_the_satip_server(inside):
    """TVHeadend looks for no server; it gets the address of this page."""
    page = inside.description("127.0.0.1")
    assert "urn:ses-com:device:SatIPServer:1" in page
    assert "DVBS2-1,DVBT2-1,DVBC2-1" in page


def test_the_program_only_works_in_a_container(inside, monkeypatch):
    """It ends every TVHeadend it can see."""
    monkeypatch.setattr(inside, "in_container", lambda: False)
    with pytest.raises(SystemExit, match="belongs in a container"):
        inside.main("stop")


# From the start to the end, with a docker that pretends


def prepare(docker, **settings):
    (place,) = places({"name": "example", **settings})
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


def test_a_satip_server_of_your_own(docker):
    """Then it needs a network, and the address goes to the program."""
    docker.answer(greeting="ready")
    place, _ = prepare(docker, satip="http://192.0.2.7:8080/desc.xml")
    (create,) = docker.calls("create")
    assert "--network=bridge" in create and "--publish" not in create
    assert create.endswith("serve http://192.0.2.7:8080/desc.xml")
    place.release()


@pytest.mark.parametrize("satip", ["192.0.2.7", "file:///etc/passwd", "http://"])
def test_a_satip_server_is_an_address(satip):
    with pytest.raises((ConfigError, ValueError), match="satip"):
        places({"satip": satip})


def test_tvheadend_that_does_not_start(docker):
    docker.answer(greeting="failed: no reason")
    with pytest.raises(NoResult, match="TVHeadend did not start: failed: no reason"):
        prepare(docker)
    assert docker.containers == []


# What belongs to it


def test_everything_is_installed():
    """Also for whoever installs this without a clone."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    data = project["tool"]["setuptools"]["data-files"]
    for name in ("services/tvheadend", "clients/kodi"):
        folder = ROOT / "docker" / name
        here = [path.relative_to(ROOT).as_posix() for path in folder.iterdir() if path.is_file()]
        assert sorted(data[f"share/dvb-testfarm/docker/{name}"]) == sorted(here)


def test_the_guide_explains_every_answer():
    guide = (ROOT / "docs/tvheadend.md").read_text(encoding="utf-8")
    for name in Loaded.__dataclass_fields__:
        assert f"| `{name}` |" in guide, name


def test_the_guide_has_the_example():
    guide = (ROOT / "docs/tvheadend.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```\w+\n(.*?)```", guide, re.DOTALL)
    for name in ("devices.yaml", "test_channels.py"):
        text = (ROOT / "examples/servers" / name).read_text(encoding="utf-8")
        assert re.sub(r"\A# SPDX.*\n", "", text) in blocks, name


def test_the_answer_of_a_call_that_is_refused(inside, monkeypatch):
    """TVHeadend answers with a page of html then."""
    import io
    import urllib.error

    def refuse(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 400, "Bad Request", {}, io.BytesIO())

    monkeypatch.setattr(inside.urllib.request, "urlopen", refuse)
    with pytest.raises(inside.Refused, match="mpegts/network/create: 400"):
        inside.call("mpegts/network/create", {"conf": {"a": 1}})


def test_a_call_writes_objects_as_json(inside, monkeypatch):
    import io

    sent = {}

    def take(request, timeout):
        sent["url"], sent["data"] = request.full_url, request.data
        return io.BytesIO(json.dumps({"uuid": "1"}).encode())

    monkeypatch.setattr(inside.urllib.request, "urlopen", take)
    assert inside.call("mpegts/network/create", {"class": "x", "conf": {"a": 1}}) == {"uuid": "1"}
    assert sent["url"].endswith("/api/mpegts/network/create")
    assert sent["data"] == b"class=x&conf=%7B%22a%22%3A+1%7D"
