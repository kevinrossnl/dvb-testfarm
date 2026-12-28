# SPDX-License-Identifier: GPL-2.0-or-later
"""The real TVHeadend, in Docker. Skipped without it, and in CI."""

import os
import shutil
import signal
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from dvb_testfarm.config import parse_config
from dvb_testfarm.modules.tables import Service, evening
from dvb_testfarm.needs import Needs
from dvb_testfarm.places.base import build_places, load_kinds
from dvb_testfarm.secrets import SecretStore
from dvb_testfarm.services import Services
from dvb_testfarm.services.broadcast import broadcast
from dvb_testfarm.services.container import INSIDE, Container, build, folder_of
from dvb_testfarm.services.tvheadend import Channel, Programme
from dvb_testfarm.systems import ProgramError
from dvb_testfarm.wait import wait_until

EXAMPLE = Path(__file__).resolve().parents[2] / "examples/servers"
NAME = os.environ.get("DVB_TESTFARM_TVHEADEND_NAME", "dvb-testfarm-tvheadend")
SATELLITE = """[CHANNEL]
	DELIVERY_SYSTEM = DVBS2
	FREQUENCY = {}000
	POLARIZATION = HORIZONTAL
	SYMBOL_RATE = 22000000
	INNER_FEC = 2/3
	MODULATION = PSK/8
"""
CABLE = """[CHANNEL]
	DELIVERY_SYSTEM = DVBC/ANNEX_A
	FREQUENCY = {}000000
	SYMBOL_RATE = 6875000
	INNER_FEC = AUTO
	MODULATION = QAM/64
"""
AERIAL = """[CHANNEL]
	DELIVERY_SYSTEM = DVBT2
	FREQUENCY = {}000000
	BANDWIDTH_HZ = 8000000
	MODULATION = QAM/256
	TRANSMISSION_MODE = 32K
	GUARD_INTERVAL = 1/8
	STREAM_ID = 0
"""


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")


def containers():
    command = ["docker", "ps", "--all", "--format={{.Names}}", f"--filter=name={NAME}-"]
    return set(subprocess.run(command, capture_output=True, text=True, check=True).stdout.split())


@pytest.fixture
def dut():
    device = {"kind": "tvheadend", "settings": {"name": NAME}}
    config = parse_config({"devices": {"tv": device}})
    (place,) = build_places(config, load_kinds(config), SecretStore({}))
    try:
        place.prepare(Needs(), "a test")
        name = place.container
        assert name in containers()
        yield place
    finally:
        place.release()
        place.close()
    assert name not in containers()


@pytest.fixture
def farm():
    farm = Services()
    yield farm
    farm.stop()


def write(folder, name, text):
    path = folder / name
    path.write_text(text)
    return path


def frequencies(muxes):
    return sorted(mux["frequency"] for mux in muxes)


# Lists


def test_it_starts_with_nothing(dut):
    assert dut.health() == []
    assert dut.versions()["version"].startswith("4.3")
    assert dut.muxes() == []
    assert "tvheadend" in dut.logs()["tvheadend"].lower()


@pytest.mark.parametrize(
    "name, text, unit",
    [("Example-1.0E", SATELLITE, 1), ("nl-Example", CABLE, 1000), ("nl-Aerial", AERIAL, 1000)],
)
def test_a_list_twice(dut, tmp_path, name, text, unit):
    path = write(tmp_path, name, text.format(11494) + text.format(11523))
    if unit == 1000:
        path.write_text(text.format(474) + text.format(482))
    first = dut.load(path)

    assert len(first.muxes) == 2
    assert first.refused == first.adjusted == first.left_out == first.changed == []
    assert dut.load(path) == first
    dut.restart()
    assert frequencies(dut.muxes()) == frequencies(first.muxes)


def test_lists_take_the_place_of_the_ones_before(dut, tmp_path):
    dut.load(write(tmp_path, "nl-One", CABLE.format(114)))
    lists = (
        write(tmp_path, "nl-Two", CABLE.format(122)),
        write(tmp_path, "nl-T", AERIAL.format(474)),
    )
    assert frequencies(dut.load(*lists).muxes) == [122000000, 474000000]


def test_a_position_of_the_satellite(dut, tmp_path):
    dut.load(write(tmp_path, "Example-19.2E", SATELLITE.format(11494)))
    (network,) = dut.rows("mpegts/network/grid")
    assert (network["networkname"], network["orbital_pos"]) == ("Example-19.2E", "19.2E")


def test_a_transponder_that_cannot_be_used(dut, tmp_path):
    wrong = CABLE.format(122).replace("QAM/64", "QAM/63")
    loaded = dut.load(write(tmp_path, "nl-Example", CABLE.format(114) + wrong))
    assert loaded.refused == ["nl-Example, line 7: MODULATION = QAM/63"]
    assert frequencies(loaded.muxes) == [114000000]


def test_a_call_that_is_refused(dut):
    with pytest.raises(ProgramError, match="no/such/thing: 404"):
        dut.ask("no/such/thing")
    dut.stop_program()
    with pytest.raises(ProgramError, match="does not answer"):
        dut.ask("serverinfo")
    dut.stop_program()  # harmless
    dut.start_program()
    assert dut.ask("serverinfo")["name"] == "Tvheadend"


# With a signal


def test_the_same_channels_and_guide_come_out(dut, farm, tmp_path):
    """What is on air is known, so every difference is a fault."""
    start = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=5)
    on_air = [
        Service(101, "First", events=evening(start, "News", "Weather")),
        Service(102, "Zigö", events=evening(start, "A film")),
    ]
    data = broadcast(on_air, tsid=7, onid=8)
    farm.start("satip", files={"on_air.ts": data}, beside=dut, frequencies=[11494])
    dut.load(write(tmp_path, "Example-1.0E", SATELLITE.format(11494) + SATELLITE.format(11523)))

    found = dut.scan()

    assert found.channels == [Channel("First", 101, 7, 8), Channel("Zigö", 102, 7, 8)]
    assert found.silent == ["11523H"]
    assert dut.channels() == found.channels
    begin = int(start.timestamp())
    assert dut.guide() == [
        Programme("First", begin, begin + 1800, "News"),
        Programme("First", begin + 1800, begin + 3600, "Weather"),
        Programme("Zigö", begin, begin + 1800, "A film"),
    ]


@pytest.mark.parametrize("name, text", [("nl-Example", CABLE), ("nl-Aerial", AERIAL)])
def test_cable_and_an_aerial(dut, farm, tmp_path, name, text):
    farm.start("satip", files={"on_air.ts": broadcast([Service(1, "One")])}, beside=dut)
    dut.load(write(tmp_path, name, text.format(474)))
    assert dut.scan().channels == [Channel("One", 1, 1, 1)]


def test_a_search_without_a_signal(dut, tmp_path):
    """No server at all: that is an answer too."""
    dut.load(write(tmp_path, "nl-Example", CABLE.format(114)))
    found = dut.scan()
    assert (found.channels, found.silent) == ([], ["114MHz"])
    assert dut.guide() == []


def test_a_satip_server_somewhere_else(farm, tmp_path):
    """The setting `satip`. This server is in a container with a network of its own."""
    recipe = folder_of("docker/services/tvheadend")
    server = Container(f"{NAME}-server", farm.run_id)
    try:
        program = (
            "import http.server, sys, threading;"
            f" sys.path.insert(0, '{INSIDE}'); import tvheadend;"
            " page = http.server.HTTPServer(('', 8875), tvheadend.Page);"
            " threading.Thread(target=page.serve_forever, daemon=True).start();"
            " print('ready', flush=True); sys.stdin.read()"
        )
        server.start(build(NAME, recipe), "python3", "-c", program)
        assert server.expect(1, 30, "the server") == "ready"
        beside = SimpleNamespace(container=server.name, receiver=False)
        farm.start("satip", files={"on_air.ts": broadcast([Service(1, "One")])}, beside=beside)
        address = server.execute(["hostname", "-i"]).stdout.decode().split()[0]
        settings = {"name": NAME, "satip": f"http://{address}:8875/desc.xml"}
        config = parse_config({"devices": {"tv": {"kind": "tvheadend", "settings": settings}}})
        (place,) = build_places(config, load_kinds(config), SecretStore({}))
        try:
            place.prepare(Needs(), "a test")
            place.load(write(tmp_path, "nl-Example", CABLE.format(114)))
            assert place.scan().channels == [Channel("One", 1, 1, 1)]
            assert "SETUP rtsp://" + address in farm.running[-1].service.log()
        finally:
            place.release()
            place.close()
    finally:
        farm.stop()
        server.remove()


# What stays behind


def pytest_command(*options):
    # A program that was started in the background ignores SIGINT, and passes that on.
    program = (
        "import signal, sys, pytest;"
        " signal.signal(signal.SIGINT, signal.default_int_handler);"
        " sys.exit(pytest.main(sys.argv[1:]))"
    )
    return [sys.executable, "-c", program, *options, "-p", "no:cacheprovider"]


def test_the_example():
    done = subprocess.run(
        pytest_command(f"--rootdir={EXAMPLE}", "--dut-impact=reversible"),
        cwd=EXAMPLE,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout
    assert "1 passed" in done.stdout and "skipped" not in done.stdout


@pytest.mark.parametrize("how", ["by itself", signal.SIGINT, signal.SIGKILL])
def test_nothing_stays_behind(tmp_path, how):
    """The test of a user ends, or is stopped with Ctrl-C, or pytest is killed."""
    (tmp_path / "devices.yaml").write_text(
        f"devices: {{tv: {{kind: tvheadend, settings: {{name: {NAME}}}}}}}"
    )
    (tmp_path / "test_it.py").write_text(
        "import pathlib, time, pytest\n"
        '@pytest.mark.dut("system=tvheadend", impact="safe")\n'
        "def test_it(dut):\n"
        '    here = pathlib.Path(__file__).with_name("new")\n'
        "    here.write_text(dut.container)\n"
        '    here.rename(here.with_name("started"))\n'
        f"    time.sleep({3 if how == 'by itself' else 120})\n"
    )
    process = subprocess.Popen(
        pytest_command(f"--rootdir={tmp_path}"),
        cwd=tmp_path,
        stdout=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        wait_until((tmp_path / "started").exists, 90, "the test to start")
        name = (tmp_path / "started").read_text()
        assert name in containers()
        if how == signal.SIGKILL:
            process.kill()
            wait_until(lambda: name not in containers(), 30, "the container to go away")
            return
        if how == signal.SIGINT:
            os.killpg(process.pid, how)
        assert process.wait(60) == (0 if how == "by itself" else pytest.ExitCode.INTERRUPTED)
        assert name not in containers()
    finally:
        process.kill()
        process.wait()
