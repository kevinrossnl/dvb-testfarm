# SPDX-License-Identifier: GPL-2.0-or-later
"""Give the same lists to TVHeadend and to VDR, and say how each of them did.

    python -m dvb_testfarm.serverround LISTS --signal

LISTS is a folder with `dvbv5` (for TVHeadend) and `vdr` in it, each with lists of transponders in
the format of that name, also in folders below. Every client starts in a container of its own.

    lists    every list is taken as it is, and the second time gives the same
    signal   with --signal: a made-up transponder comes in over SAT>IP. The client finds exactly
             its channels and its guide
    scan     with --satip: TVHeadend searches the lists with a real SAT>IP server
    kodi     after signal or scan: Kodi connects to that TVHeadend, has the same channels, and
             plays one

docs/tvheadend.md explains it. The exit code is 0 when all passed, 1 when something failed, and 2
when nothing failed but something had no result.
"""

import argparse
import contextlib
import json
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from pathlib import Path

from .clients.kodi import Kodi
from .config import parse_config
from .modules.tables import Service, evening, satellite
from .needs import Needs
from .outcome import NoResult, Outcome
from .places.base import build_places, load_kinds
from .secrets import SecretStore
from .services import Services
from .services.broadcast import broadcast
from .services.tvheadend import Channel, Programme, read_list
from .wait import wait_until

FORMATS = {"tvheadend": "dvbv5", "vdr": "vdr"}
NO_LISTS = ("*.md", "*.gz", "*.txt", "SHA256SUMS", "LICENSE", ".*")
GROUP = 100  # lists that TVHeadend gets at once
SHORT = 5  # so many differences are in the answer

# The made-up transponder. VDR has a tuner for satellite only, and wants a position it knows.
POSITION, FREQUENCY, SYMBOL_RATE = "19.2E", 11494, 22000
TRANSPORT, NETWORK = 7, 8
FOR_TVHEADEND = f"""[CHANNEL]
DELIVERY_SYSTEM = DVBS2
FREQUENCY = {FREQUENCY}000
POLARIZATION = HORIZONTAL
SYMBOL_RATE = {SYMBOL_RATE}000
INNER_FEC = 2/3
MODULATION = PSK/8
"""
FOR_VDR = (
    f"{FREQUENCY} H;Example:{FREQUENCY}:HC23M5O35P0S1:S{POSITION}:{SYMBOL_RATE}:0:0:0:0:1:0:0:0\n"
)
VDR_SETUP = "/var/lib/vdr/setup.conf"
# Look for new channels, tune through the server beside it, and read the guide from there.
VDR_TUNES = b"UpdateChannels = 5\nsatip.OperatingMode = 3\nsatip.EnableEITScan = 1\n"
VDR_LIMIT = 120


@dataclass(frozen=True)
class Verdict:
    """How one client did in one check."""

    client: str
    check: str
    outcome: str
    detail: str


# Lists


def lists_in(folder, client, only=()):
    """Return the paths of the lists for a client.

    only   patterns for names without `.conf`, such as "nl-*"; every pattern needs a match
    """
    folder = Path(folder) / FORMATS[client]
    found = [
        path
        for path in sorted(folder.rglob("*"))
        if path.is_file() and not any(fnmatchcase(path.name, pattern) for pattern in NO_LISTS)
    ]
    names = {path: path.name.removesuffix(".conf") for path in found}
    for pattern in only:
        if not any(fnmatchcase(name, pattern) for name in names.values()):
            raise ValueError(f"there are no lists {pattern} in {folder}")
    if only:
        found = [path for path in found if any(fnmatchcase(names[path], each) for each in only)]
    if not found:
        raise ValueError(f"there are no lists in {folder}")
    return found


def groups(paths, size=GROUP):
    """Divide lists into groups, without the same name twice in one of them."""
    result = []
    for path in paths:
        for group in result:
            if len(group) < size and path.name not in {other.name for other in group}:
                group.append(path)
                break
        else:
            result.append([path])
    return result


def origin(mux, paths):
    """Return the names of the lists that have this mux."""
    return ", ".join(
        path.name for path in paths if mux in read_list(path.read_text(encoding="utf-8")).muxes
    )


# What was found


def channel_of_vdr(line):
    """Return a line of channels.conf as `Channel`; None when it is only a transponder."""
    fields = line.split(":")
    service, network, transport = map(int, fields[-4:-1])
    if not transport and not network:
        return None
    return Channel(fields[0].partition(";")[0].partition(",")[0], service, transport, network)


def guide_of_vdr(lines):
    """Return the answer of VDR to LSTE as a list of `Programme`."""
    result, channel, start, length = [], "", 0, 0
    for line in lines:
        kind, _, rest = line.partition(" ")
        if kind == "C":
            channel = rest.partition(" ")[2]
        elif kind == "E" and rest[:1].isdigit():
            start, length = map(int, rest.split()[1:3])
        elif kind == "T":
            result.append(Programme(channel, start, start + length, rest))
    return sorted(result)


def differences(sent, found):
    """Return what is missing and what is too many, as text."""
    missing, more = Counter(sent) - Counter(found), Counter(found) - Counter(sent)
    return [f"missing: {each}" for each in sorted(missing.elements())] + [
        f"too many: {each}" for each in sorted(more.elements())
    ]


def nothing_wrong(problems):
    if problems:
        rest = f" and {len(problems) - SHORT} more" if len(problems) > SHORT else ""
        raise AssertionError("; ".join(map(str, problems[:SHORT])) + rest)


def on_air():
    """Return (channels, their services and events) of the made-up transponder."""
    start = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=5)
    services = [
        Service(101, "First", events=evening(start, "News", "Weather")),
        Service(102, "Zigö", events=evening(start, "A film")),
    ]
    channels = [Channel(each.name, each.id, TRANSPORT, NETWORK) for each in services]
    begin = int(start.timestamp())
    guide = [
        Programme(
            each.name,
            begin + 1800 * number,
            begin + 1800 * (number + 1),
            event.title,
        )
        for each in services
        for number, event in enumerate(each.events)
    ]
    return services, sorted(channels), sorted(guide)


# The clients


class Client:
    """One client in a container, with a server for the signal when it needs one."""

    settings = {}

    def __init__(self, name, options):
        self.name, self.options = name, options
        self.farm = Services()
        self.dut = None

    def __enter__(self):
        device = {"kind": self.name, "settings": self.settings}
        config = parse_config({"devices": {self.name: device}})
        (self.dut,) = build_places(config, load_kinds(config), SecretStore({}))
        try:
            self.dut.prepare(Needs(), "the round of servers")
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *problem):
        try:
            self.farm.stop()
        finally:
            try:
                self.dut.release()
            finally:
                self.dut.close()

    def checks(self):
        """Return what to do, as [(name, function)]. A function returns what it saw."""
        result = [("lists", self.check_lists)]
        if self.options.signal:
            result.append(("signal", self.check_signal))
        return result

    def paths(self):
        return lists_in(self.options.lists, self.name, self.options.only)

    def send(self):
        """Start the made-up transponder, and return its channels and its guide."""
        services, channels, guide = on_air()
        tuning = satellite(FREQUENCY * 1000, round(float(POSITION[:-1]) * 10), "h", SYMBOL_RATE)
        data = broadcast(services, tsid=TRANSPORT, onid=NETWORK, tuning=tuning)
        self.farm.start(
            "satip", files={"on_air.ts": data}, beside=self.dut, frequencies=[FREQUENCY]
        )
        return channels, guide


class TvheadendClient(Client):
    def __init__(self, name, options):
        super().__init__(name, options)
        self.settings = {"satip": options.satip} if options.satip else {}

    def checks(self):
        result = super().checks()
        if self.options.satip:
            result.append(("scan", self.check_scan))
        if len(result) > 1:
            result.append(("kodi", self.check_kodi))
        return result

    def check_lists(self):
        paths, muxes, adjusted, problems = self.paths(), 0, 0, []
        for group in groups(paths):
            first = self.dut.load(*group)
            problems += [f"refused: {what}" for what in first.refused]
            problems += [f"left out of {origin(mux, group)}: {mux}" for mux in first.left_out]
            problems += [f"changed: {mux}" for mux in first.changed]
            if self.dut.load(*group) != first:
                problems.append(f"another outcome the second time: {group[0].name} and on")
            muxes, adjusted = muxes + len(first.muxes), adjusted + len(first.adjusted)
        nothing_wrong(problems)
        return f"{len(paths)} lists, {muxes} muxes, {adjusted} values became AUTO"

    def check_signal(self):
        channels, guide = self.send()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, f"Example-{POSITION}")
            path.write_text(FOR_TVHEADEND)
            self.dut.load(path)
        found = self.dut.scan()
        nothing_wrong(differences(channels, found.channels))
        nothing_wrong(differences(guide, self.dut.guide()))
        return f"{len(channels)} channels and {len(guide)} events, as they were sent"

    def check_scan(self):
        self.dut.load(*self.paths())
        found = self.dut.scan(sources=self.options.source or None)
        if not found.channels:
            raise AssertionError(f"no channels; without a signal: {len(found.silent)} muxes")
        return f"{len(found.channels)} channels; without a signal: {len(found.silent)} muxes"

    def check_kodi(self):
        channels = [channel.name for channel in self.dut.channels()]
        if not channels:
            raise AssertionError("TVHeadend has no channels for Kodi")
        with Kodi(beside=self.dut) as kodi:
            client = kodi.client()
            if not client["enabled"] or not client["connected"]:
                raise AssertionError(f"pvr.hts is not connected: {client}")
            nothing_wrong(differences(channels, kodi.channels(count=len(channels))))
            problems = []
            # With a real signal some channels are encrypted.
            for name in list(dict.fromkeys(channels))[:SHORT]:
                try:
                    shown = kodi.play(name)
                except AssertionError as error:
                    problems.append(error)
                else:
                    size = f"{shown.width}x{shown.height}"
                    return f"pvr.hts {client['version']}, {len(channels)} channels, {name}: {size}"
        raise AssertionError("; ".join(map(str, problems)))


class VdrClient(Client):
    def check_lists(self):
        paths = self.paths()
        first = self.dut.load(*paths)
        problems = [f"refused: {what}" for what in first.refused]
        problems += [f"changed: {line}" for line in first.changed]
        if not first.channels:
            problems.append("VDR has no channels")
        # With a line that VDR refuses it has nothing at all, so a second time says no more.
        nothing_wrong(problems)
        if self.dut.load(*paths) != first:
            raise AssertionError("another outcome the second time")
        return f"{len(paths)} lists, {len(first.channels)} channels, {len(first.left_out)} double"

    def check_signal(self):
        channels, guide = self.send()
        self.dut.stop_program()
        self.dut.write(VDR_SETUP, VDR_TUNES)
        self.dut.load(FOR_VDR.encode())
        self.dut.svdrp("SCAN")

        def found():
            lines = filter(None, map(channel_of_vdr, self.dut.channels()))
            return sorted(lines), guide_of_vdr(self.dut.svdrp("LSTE"))

        with contextlib.suppress(TimeoutError):  # what it does have says more
            wait_until(lambda: found() == (channels, guide), VDR_LIMIT, "VDR to search", interval=2)
        have = found()
        nothing_wrong(differences(channels, have[0]))
        nothing_wrong(differences(guide, have[1]))
        return f"{len(channels)} channels and {len(guide)} events, as they were sent"


CLIENTS = {"tvheadend": TvheadendClient, "vdr": VdrClient}


# The round


def outcome_of(client, check, action):
    """Do one check, and return its `Verdict`. Ctrl-C is passed on."""
    try:
        outcome, detail = Outcome.PASSED, action()
    except NoResult as error:
        outcome, detail = Outcome.NO_RESULT, error.detail
    except Exception as error:
        outcome, detail = Outcome.FAILED, str(error) or type(error).__name__
    return Verdict(client, check, str(outcome), " ".join(detail.split()))


def go(name, make, options):
    """Give the verdicts of one client. What goes wrong here does not stop the next one."""
    running = make(name, options)
    try:
        with running:
            for check, action in running.checks():
                yield outcome_of(name, check, action)
    except NoResult as error:
        yield Verdict(name, "container", str(Outcome.NO_RESULT), " ".join(error.detail.split()))


def position_and_number(text):
    position, equals, number = text.partition("=")
    if not equals or not number.isdigit():
        raise argparse.ArgumentTypeError("write it as 19.2E=1")
    return position, int(number)


def main(arguments=None):
    parser = argparse.ArgumentParser(
        prog="python -m dvb_testfarm.serverround",
        description="Give the same lists to TVHeadend and VDR, and say how each of them did.",
    )
    parser.add_argument("lists", type=Path, help="the folder with `dvbv5` and `vdr`")
    parser.add_argument(
        "--client", action="append", choices=list(CLIENTS), help="only this one; can be repeated"
    )
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="PATTERN",
        help='only lists with such a name, as in "nl-*"; can be repeated',
    )
    parser.add_argument(
        "--signal", action="store_true", help="also search a made-up transponder, and use Kodi"
    )
    parser.add_argument(
        "--satip",
        metavar="URL",
        help="also search the lists with this SAT>IP server: the address of its description."
        " Only TVHeadend; choose few lists with --only",
    )
    parser.add_argument(
        "--source",
        action="append",
        default=[],
        type=position_and_number,
        metavar="POSITION=NUMBER",
        help="with --satip: which satellite of the server a position is, as in 19.2E=1",
    )
    parser.add_argument("--json", type=Path, metavar="FILE", help="also write the outcome here")
    options = parser.parse_args(arguments)
    if options.signal and options.satip:
        parser.error("--signal brings its own server; use it without --satip")
    if options.satip and not options.only:
        parser.error("--satip searches every transponder; choose lists with --only")
    options.source = dict(options.source)

    print("| Client | Check | Outcome | What was seen |\n|---|---|---|---|", flush=True)
    verdicts = []
    for name in options.client or CLIENTS:
        for each in go(name, CLIENTS[name], options):
            verdicts.append(each)
            print(f"| {each.client} | {each.check} | {each.outcome} | {each.detail} |", flush=True)
            if options.json:
                rows = [asdict(row) for row in verdicts]
                options.json.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    outcomes = {each.outcome for each in verdicts}
    if Outcome.FAILED in outcomes:
        return 1
    return 2 if Outcome.NO_RESULT in outcomes else 0


if __name__ == "__main__":
    sys.exit(main())
