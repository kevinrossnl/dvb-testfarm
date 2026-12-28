# SPDX-License-Identifier: GPL-2.0-or-later
"""Fill an enigma2 with channels, recordings and a timer, or its screens stay empty."""

import io
import tarfile
from pathlib import Path

from dvb_testfarm.modules import tables
from dvb_testfarm.modules.stream import PretendTuner, Transponder
from dvb_testfarm.wait import wait_until

MEDIA = Path(__file__).resolve().parents[2] / "media/test.ts"
PLACE = "00c00000:0001:0001"
NAMES = {1: "First", 2: "Second channel", 3: "Dritter Kanal", 4: "çéü ß", 5: "x" * 90}


def service(number, kind=1):
    return f"1:0:{kind}:{number:X}:1:1:C00000:0:0:0:"


def lamedb():
    lines = ["eDVB services /4/", "transponders", PLACE, "\ts 11836000:27500000:0:3:192:2:0", "/"]
    lines += ["end", "services"]
    for number, name in NAMES.items():
        lines += [f"{number:04x}:00c00000:0001:0001:1:0", name, "p:Example,c:000100,c:010101"]
    return "\n".join([*lines, "end", ""]).encode()


def bouquets():
    files = {}
    for ending, kind in (("tv", 1), ("radio", 2)):
        own = [f"userbouquet.{name}.{ending}" for name in ("one", "two", "empty")]
        line = '#SERVICE 1:7:{}:0:0:0:0:0:0:0:FROM BOUQUET "{}" ORDER BY bouquet'
        index = [f"#NAME Bouquets ({ending})", *(line.format(kind, name) for name in own)]
        files[f"bouquets.{ending}"] = index
        files[own[0]] = ["#NAME One", *(f"#SERVICE {service(n)}" for n in NAMES)]
        files[own[0]][2:2] = ["#SERVICE 1:64:1:0:0:0:0:0:0:0::A marker", "#DESCRIPTION A marker"]
        files[own[1]] = ["#NAME Two", f"#SERVICE {service(2)}"]
        files[own[1]].append("#SERVICE 4097:0:1:0:0:0:0:0:0:0:http%3a//127.0.0.1/a.ts:Stream")
        files[own[2]] = ["#NAME Empty"]
    return {
        f"etc/enigma2/{name}": "\n".join([*lines, ""]).encode() for name, lines in files.items()
    }


def recordings(odd):
    """Return recordings; `odd` ones have names that an old camera or a broken disk gives."""
    video = MEDIA.read_bytes()
    names = [b"20260101 2000 - First - A film", b"20260102 2100 - Second - Another film"]
    if odd:
        names += [
            b"caf\xe9",
            b"\xff\xfe",
            b"new\nline",
            b"100% %s {x}",
            b"y" * 250,
            b"\\c00ff0000red",
        ]
    files = {}
    for name in names:
        files[b"media/hdd/movie/" + name + b".ts"] = video
        meta = [
            service(1).encode(),
            name[:80].replace(b"\n", b" "),
            b"A description",
            b"1767294000",
            b"",
            b"900000",
            b"%d" % len(video),
        ]
        if len(name) < 200:
            files[b"media/hdd/movie/" + name + b".ts.meta"] = b"\n".join([*meta, b""])
    files[b"media/hdd/movie/folder/one.mkv"] = b"no film"
    files[b"media/hdd/movie/picture.jpg"] = b"no picture"
    files[b"media/hdd/movie/song.mp3"] = b"no song"
    if odd:
        files[b"media/hdd/movie/d\xefr/in.ts"] = video
    return files


def archive(files):
    result = io.BytesIO()
    with tarfile.open(
        fileobj=result, mode="w", format=tarfile.GNU_FORMAT, errors="surrogateescape"
    ) as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(
                name.decode("utf-8", "surrogateescape") if isinstance(name, bytes) else name
            )
            info.size, info.mode = len(data), 0o644
            tar.addfile(info, io.BytesIO(data))
    return result.getvalue()


FILL = """
from time import time
from enigma import eEPGCache, eServiceReference
from ServiceReference import ServiceReference
from RecordTimer import RecordTimerEntry

now = int(time()) // 1800 * 1800
cache, told = eEPGCache.getInstance(), []
for number in range(1, 5):
    ref = "1:0:1:%X:1:1:C00000:0:0:0:" % number
    events = [
        (now + 1800 * n, 1800, "Title %d" % n, "Short", "Long text " * 20, 0x10, n + 1)
        for n in range(40)
    ]
    try:
        cache.importEvents(ref, events)
    except Exception as error:
        told.append(repr(error))
for n in (1, 2):
    begin = now + n * 86400
    service = ServiceReference("1:0:1:%X:1:1:C00000:0:0:0:" % n)
    timer = RecordTimerEntry(service, begin, begin + 3600, "Timer %d" % n, "text", None)
    timer.log(0, "a line in the log")
    session.nav.RecordTimer.record(timer)
result = told
"""


# The channels on the satellite of the pretended tuner instead: another position, and
# the frequency and the symbol rate that go with it.
LIVE = ((b"C00000", b"640000"), (b"00c00000", b"00640000"))
LIVE += ((b"11836000:27500000:0:3:192:", b"11000000:22000000:0:3:100:"),)
WATCH = """
from enigma import eServiceReference
session.nav.playService(eServiceReference("1:0:1:1:1:1:640000:0:0:0:"))
"""


def live(text):
    for old, new in LIVE:
        text = text.replace(old, new)
    return text


def watch(dut):
    """Fill it with channels that are on air, and return what plays the first one."""
    tuner = PretendTuner(dut)
    channels = [tables.Service(number, name, number=number) for number, name in NAMES.items()]
    data = tables.stream(tables.basic(1, 1, channels), 10)
    tuner.on_air(Transponder("dvb-s", 11000000, data, tables.RATE, "h", 22000000))
    fill(dut, change=live)
    play = live(FILL.encode()).decode() + WATCH
    dut.python(play)
    wait_until(tuner.locked, 30, "a channel")
    return play


def fill(dut, odd=False, change=lambda data: data):
    """Put everything there and start enigma2 again."""
    dut.python("result = None")
    dut.stop_enigma2()
    files = {"etc/enigma2/lamedb": lamedb(), **bouquets()}
    files = {**{name: change(data) for name, data in files.items()}, **recordings(odd)}
    dut.write("/tmp/home.tar", archive(files))
    done = dut.run(["tar", "xf", "/tmp/home.tar", "-C", "/"])
    assert done.code == 0, done.stderr
    dut.start_enigma2()
    return dut.python(FILL)
