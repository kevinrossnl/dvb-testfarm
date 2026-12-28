# SPDX-License-Identifier: GPL-2.0-or-later
"""The real thing: enigma2 for the pc searches, reads the EPG and records, without a tuner.

These tests need Docker. They are skipped without it, and on the machines of CI,
where enigma2 would be built again every time.
"""

import os
import shutil
import subprocess

import pytest


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")

NAME = os.environ.get("DVB_TESTFARM_NAME", "dvb-testfarm-pc")
DEVICES = f"""
devices:
  pc:
    kind: pc
    impact: reversible
    settings:
      name: {NAME}
      cpus: {min(6, os.cpu_count())}
"""
START = """
import re
from datetime import UTC, datetime, timedelta

import pytest

from dvb_testfarm.modules import tables
from dvb_testfarm.modules.stream import CABLE, PretendTuner, Transponder, rate_of
from dvb_testfarm.services import media
from dvb_testfarm.wait import wait_until

pytestmark = pytest.mark.dut("enigma2.python", "pretend-tuner", impact="safe")
SERVICES = [
    tables.Service(101, "News", number=1),
    tables.Service(102, "Sport", number=2),
    tables.Service(103, "Musik für alle", type=tables.RADIO),
]
KINDS = {"dvb-s": (11000000, "h"), "dvb-c": (306000, None), "dvb-t": (506000, None)}

def on(system, services=SERVICES, **options):
    frequency, polarisation = KINDS[system]
    data = tables.stream(tables.basic(1, 0x20FA, services, **options), 10)
    return Transponder(system, frequency, data, tables.RATE, polarisation)
"""


@pytest.fixture
def run(pytester):
    (pytester.path / "devices.yaml").write_text(DEVICES)

    def run(source):
        pytester.makepyfile(START + source)
        return pytester.runpytest_subprocess()

    return run


def test_search(run):
    """The same stream gives the same list: in enigma2 as it runs, and in a new one."""
    result = run(
        """
LISTS = {}

def channels(dut):
    # Not everything in this file is a result of the search. enigma2 marks a channel
    # as new (f:40) until it is found again. It does not wait for the last PMT, so
    # whether it already knows a pid (c:) depends on the moment.
    return re.sub(r",(f:40|c:[0-9a-f]+)", "", dut.read("/etc/enigma2/lamedb").decode())

@pytest.mark.parametrize("round", [1, 2])
@pytest.mark.parametrize("system", KINDS)
def test_it(dut, system, round):
    tuner, transponder = PretendTuner(dut), on(system)
    tuner.on_air(transponder)
    found = tuner.scan(transponder)
    file = channels(dut)
    assert [name for name, _ in found] == ["News", "Sport", "Musik für alle"]
    assert tuner.scan(transponder) == found
    assert channels(dut) == file
    assert LISTS.setdefault(system, (found, file)) == (found, file)

def test_after_a_restart(dut):
    tuner, transponder = PretendTuner(dut), on("dvb-c")
    tuner.on_air(transponder)
    found = tuner.scan(transponder)
    dut.stop_enigma2()
    dut.start_enigma2()
    assert tuner.scan(transponder) == found

def test_nothing_on_air(dut):
    assert PretendTuner(dut).scan(on("dvb-c")) == []
"""
    )
    result.assert_outcomes(passed=8)


def test_search_through_the_network(run):
    """The NIT of the first transponder says where the second one is."""
    result = run(
        """
def test_it(dut):
    first, second = 11000000, 11040000
    network = [
        (tsid, 0x20FA, tables.satellite(frequency, 100, "h", 22000000))
        for tsid, frequency in ((1, first), (2, second))
    ]
    air = []
    for (tsid, onid, _), frequency, service in zip(network, (first, second), SERVICES[:2]):
        own = [t for t in tables.basic(tsid, onid, [service]) if t.pid != tables.NIT]
        own.append(tables.Table(tables.NIT, tables.nit(onid, network), 1))
        data = tables.stream(own, 10)
        air.append(Transponder("dvb-s", frequency, data, tables.RATE, "h", 22000000))
    tuner = PretendTuner(dut)
    tuner.on_air(*air)
    assert [name for name, _ in tuner.scan(air[0])] == ["News"]
    found = tuner.scan(air[0], network_search=True)
    assert [name for name, _ in found] == ["News", "Sport"]
"""
    )
    result.assert_outcomes(passed=1)


def test_epg_and_signal(run):
    result = run(
        """
def test_it(dut):
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    events = tables.evening(now - timedelta(minutes=10), "Now: ä é", "Next", "Later")
    transponder = on("dvb-c", [tables.Service(101, "News", events=events)], now=now)
    tuner = PretendTuner(dut)
    tuner.on_air(transponder)
    ((_, reference),) = tuner.scan(transponder)
    assert tuner.events(reference) == []

    tuner.play(reference)

    wanted = [(int(each.start.timestamp()), 1800, each.title) for each in events]
    wait_until(lambda: tuner.events(reference) == wanted, 30, "the EPG")
    assert tuner.locked()
    tuner.signal(False, CABLE)
    wait_until(lambda: not tuner.locked(), 10, "the loss of the signal")
    tuner.signal(True, CABLE)
    wait_until(tuner.locked, 10, "the signal")
"""
    )
    result.assert_outcomes(passed=1)


def test_recording_is_what_was_on_air(run):
    result = run(
        """
def pid(packet):
    return (packet[1] & 0x1F) << 8 | packet[2]

def packets(data):
    return [data[at : at + 188] for at in range(0, len(data), 188)]

def test_it(dut):
    data = media("test.ts").read_bytes()
    transponder = Transponder("dvb-c", 306000, data, rate_of(data))
    tuner = PretendTuner(dut)
    tuner.on_air(transponder)
    ((name, reference),) = tuner.scan(transponder)
    assert name == "Test service"
    dut.python(
        "from enigma import eServiceReference\\n"
        f"recording = session.nav.recordService(eServiceReference({reference!r}))\\n"
        "recording.prepare('/tmp/test.ts', 0, 0, 0, 'name', '', '')\\n"
        "recording.start()\\n"
        "session.dvb_testfarm_recording = recording"
    )
    wait_until(
        lambda: dut.run(["stat", "-c", "%s", "/tmp/test.ts"]).stdout.strip().isdigit()
        and int(dut.run(["stat", "-c", "%s", "/tmp/test.ts"]).stdout) > 500_000,
        40,
        "the recording",
    )
    dut.python(
        "session.dvb_testfarm_recording.stop()\\n"
        "session.nav.stopRecordService(session.dvb_testfarm_recording)\\n"
        "del session.dvb_testfarm_recording"
    )
    recorded = packets(dut.read("/tmp/test.ts"))
    # Picture and sound; enigma2 makes its own tables at the start of a file.
    streams = {256, 257, 258}
    sent = [packet for packet in packets(data) if pid(packet) in streams]
    kept = [packet for packet in recorded if pid(packet) in streams]
    assert {pid(packet) for packet in kept} == streams
    first = sent.index(kept[0])
    assert kept == (sent * 3)[first : first + len(kept)]
    assert tuner.ask(asked=True)["lost"] == 0
"""
    )
    result.assert_outcomes(passed=1)


def test_search_with_the_list_of_enigma2(run):
    """A list with a mistake finds nothing, with the tuner that is strict."""
    result = run(
        """
SATELLITES = '''<satellites>
<sat name="Example (19.2E)" flags="0" position="192">
{}
</sat></satellites>'''
RIGHT = {"frequency": 11000000, "symbol_rate": 22000000, "polarization": 0, "fec_inner": 3,
         "system": 1, "modulation": 2}
STRICT = {"generation": 2, "modulation": "8psk", "fec": "3/4", "stream": None}

def listed(*transponders):
    lines = (
        " ".join(f'{name}="{value}"' for name, value in each.items()) for each in transponders
    )
    return SATELLITES.format("\\n".join(f"<transponder {line}/>" for line in lines)).encode()

@pytest.mark.parametrize("wrong", [
    {}, {"fec_inner": 0}, {"modulation": 1}, {"fec_inner": 4}, {"system": 0},
    {"is_id": 5, "pls_mode": 1, "pls_code": 0}, {"polarization": 1},
])
def test_satellite(dut, wrong):
    tuner = PretendTuner(dut)
    data = tables.stream(tables.basic(1, 0x20FA, SERVICES), 10)
    air = Transponder("dvb-s", 11000000, data, tables.RATE, "h", 22000000, strict=STRICT)
    tuner.use_lists(satellites=listed({**RIGHT, **wrong}), position=192)
    tuner.on_air(air)

    found = tuner.scan_list("dvb-s", position=192)

    print([each for each in tuner.asked() if "tune" in each])
    names = [name for name, _ in found]
    assert names == (["News", "Sport", "Musik für alle"] if wrong in ({}, {"fec_inner": 0}) else [])
    if not wrong:
        assert ":C00000:" in found[0][1]  # 19.2 east

def test_multistream(dut):
    tuner = PretendTuner(dut)
    air = []
    for stream, service in ((5, SERVICES[0]), (6, SERVICES[1])):
        data = tables.stream(tables.basic(stream, 0x20FA, [service]), 10)
        strict = {**STRICT, "stream": stream, "pls": 7}
        air.append(Transponder("dvb-s", 11000000, data, tables.RATE, "h", strict=strict))
    more = {"pls_mode": 1, "pls_code": 7}
    tuner.use_lists(satellites=listed({**RIGHT, "is_id": 6, **more}), position=192)
    tuner.on_air(*air)
    assert [name for name, _ in tuner.scan_list("dvb-s", position=192)] == ["Sport"]

@pytest.mark.parametrize("plp", [0, 1])
def test_terrestrial(dut, plp):
    tuner = PretendTuner(dut)
    data = tables.stream(tables.basic(1, 0x20FA, SERVICES), 10)
    strict = {"generation": 2, "bandwidth": 8, "plp": 1, "modulation": "256qam"}
    tuner.use_lists(terrestrial=(
        '<locations><terrestrial name="Other" flags="5"/><terrestrial name="Example" flags="5">'
        f'<transponder centre_frequency="506000000" bandwidth="0" system="1" plp_id="{plp}"/>'
        '</terrestrial></locations>'
    ).encode())
    tuner.on_air(Transponder("dvb-t", 506000, data, tables.RATE, strict=strict))
    found = tuner.scan_list("dvb-t", region="Example")
    print([each for each in tuner.asked() if "tune" in each])
    assert len(found) == (3 if plp else 0)

def test_the_lists_that_are_there(dut):
    tuner = PretendTuner(dut)
    tuner.on_air(on("dvb-c"), on("dvb-s"), on("dvb-t"))
    for system in KINDS:
        assert [name for name, _ in tuner.scan_list(system)] == ["News", "Sport", "Musik für alle"]
    with pytest.raises(AssertionError, match="no transponders for dvb-s at 192"):
        tuner.scan_list("dvb-s", position=192)
"""
    )
    result.assert_outcomes(passed=11)
