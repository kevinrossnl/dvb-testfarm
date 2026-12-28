# SPDX-License-Identifier: GPL-2.0-or-later
"""Search, zap, record and read the EPG in a real image, with the pretended tuners.

test_real_image.py runs this.
"""

from datetime import UTC, datetime, timedelta

import pytest

from dvb_testfarm.modules import tables
from dvb_testfarm.modules.stream import CABLE, PretendTuner, Transponder, rate_of
from dvb_testfarm.services import media
from dvb_testfarm.wait import wait_until

pytestmark = pytest.mark.dut("enigma2.python", "pretend-tuner", impact="reversible")

KINDS = {"dvb-s": (11000000, "h"), "dvb-c": (306000, None), "dvb-t": (506000, None)}
LIMIT = 90  # the programs are emulated


def on_air(system, services, now=None):
    frequency, polarisation = KINDS[system]
    data = tables.stream(tables.basic(1, 0x20FA, services, now=now), 10)
    return Transponder(system, frequency, data, tables.RATE, polarisation)


@pytest.mark.parametrize("system", KINDS)
def test_search(dut, system):
    services = [tables.Service(101, "News", number=1), tables.Service(102, "Musik für alle")]
    tuner, transponder = PretendTuner(dut), on_air(system, services)
    tuner.on_air(transponder)

    found = tuner.scan(transponder, limit=LIMIT)

    assert [name for name, _ in found] == ["News", "Musik für alle"]


def test_epg_and_a_lost_signal(dut):
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    events = tables.evening(now - timedelta(minutes=10), "Now: ä é", "Next")
    tuner = PretendTuner(dut)
    transponder = on_air("dvb-c", [tables.Service(101, "News", events=events)], now)
    tuner.on_air(transponder)
    ((_, reference),) = tuner.scan(transponder, limit=LIMIT)

    tuner.play(reference)
    wanted = [(int(each.start.timestamp()), 30 * 60, each.title) for each in events]
    wait_until(lambda: tuner.events(reference) == wanted, LIMIT, "the EPG")
    assert tuner.locked()
    tuner.signal(False, CABLE)
    wait_until(lambda: not tuner.locked(), LIMIT, "the loss of the signal")


def test_a_list_of_enigma2(dut):
    tuner = PretendTuner(dut)
    services = [tables.Service(101, "News")]
    listed = (
        '<satellites><sat name="Example (19.2E)" flags="0" position="192"><transponder'
        ' frequency="11000000" symbol_rate="22000000" polarization="0" fec_inner="3"'
        ' system="1" modulation="2"/></sat></satellites>'
    )
    tuner.use_lists(satellites=listed.encode(), position=192)
    tuner.on_air(*(on_air(system, services) for system in KINDS))

    found = tuner.scan_list("dvb-s", position=192, limit=LIMIT)
    assert [name for name, _ in found] == ["News"]
    assert ":C00000:" in found[0][1]  # 19.2 east
    for system in ("dvb-c", "dvb-t"):
        assert [name for name, _ in tuner.scan_list(system, limit=LIMIT)] == ["News"]


def pid(packet):
    return (packet[1] & 0x1F) << 8 | packet[2]


def packets(data):
    return [data[at : at + 188] for at in range(0, len(data), 188)]


START_RECORDING = """
from enigma import eServiceReference

recording = session.nav.recordService(eServiceReference(REFERENCE))
recording.prepare("/tmp/test.ts", 0, 0, 0, "name", "", "")
recording.start()
session.dvb_testfarm_recording = recording
"""
STOP_RECORDING = """
session.dvb_testfarm_recording.stop()
session.nav.stopRecordService(session.dvb_testfarm_recording)
del session.dvb_testfarm_recording
"""


def test_recording(dut):
    """What is in the file is what was on air, to the byte, once the recording runs."""
    data = media("test.ts").read_bytes()
    transponder = Transponder("dvb-c", KINDS["dvb-c"][0], data, rate_of(data))
    tuner = PretendTuner(dut)
    tuner.on_air(transponder)
    ((_, reference),) = tuner.scan(transponder, limit=LIMIT)

    def size():
        found = dut.run(["stat", "-c", "%s", "/tmp/test.ts"])
        return 0 if found.code else int(found.stdout)

    dut.python(START_RECORDING.replace("REFERENCE", repr(reference)))
    wait_until(lambda: size() > 500_000, LIMIT, "the recording")
    dut.python(STOP_RECORDING)

    # Picture and sound; enigma2 makes its own tables at the start of a file.
    streams = {256, 257, 258}
    sent = [packet for packet in packets(data) if pid(packet) in streams]
    kept = [packet for packet in packets(dut.read("/tmp/test.ts")) if pid(packet) in streams]
    assert {pid(packet) for packet in kept} == streams
    # The first packet can be from a moment before the others, in OpenPLi and OpenViX.
    assert len(kept) > 1000
    kept = kept[100:]
    # The same packet can be sent more than once, so there is more than one place to begin.
    starts = [number for number, packet in enumerate(sent) if packet == kept[0]]
    assert any(kept == (sent * 3)[first : first + len(kept)] for first in starts)
    assert tuner.ask(asked=True)["lost"] == 0
