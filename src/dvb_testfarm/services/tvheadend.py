# SPDX-License-Identifier: GPL-2.0-or-later
"""TVHeadend in a container: a place where a test gives it lists, and searches them.

docs/tvheadend.md explains how to use it. The service `satip` can play the part of a dish.
"""

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from ..config import ConfigError
from ..systems import ProgramError, System
from ..wait import wait_until
from .container import INSIDE
from .place import ContainerPlace

PROGRAM = f"python3 {INSIDE}/tvheadend.py"
LIMIT = 90  # a bit more than the program in the container waits
ALL = 1_000_000  # rows of an answer; without a number TVHeadend gives 50

KINDS = {
    **dict.fromkeys(("DVBS", "DVBS2"), "dvbs"),
    **dict.fromkeys(("DVBC/ANNEX_A", "DVBC/ANNEX_C"), "dvbc"),
    **dict.fromkeys(("DVBT", "DVBT2"), "dvbt"),
}
SYSTEMS = {
    **{"DVBS": "DVB-S", "DVBS2": "DVB-S2", "DVBC/ANNEX_A": "DVB-C"},
    **{"DVBC/ANNEX_C": "DVB-C/ANNEX-C", "DVBT": "DVB-T", "DVBT2": "DVB-T2"},
}
# How TVHeadend writes a value. What is not here it does not know, and it would take the first
# value of its own list without a word.
SATELLITE = {
    **{name: name for name in ("AUTO", "QPSK", "PSK/8")},
    **{"APSK/16": "16APSK", "APSK/32": "32APSK", "APSK/64": "64APSK"},
}
QAM = {f"QAM/{name}": f"QAM/{name}" for name in ("AUTO", 16, 32, 64, 128, 256)}
AERIAL = {name: name for name in ("QPSK", "QAM/AUTO", "QAM/16", "QAM/64", "QAM/256")}
FECS = {name: name for name in "AUTO NONE 1/2 2/3 3/4 3/5 4/5 5/6 7/8 8/9 9/10".split()}
PLS = {"0": "ROOT", "1": "GOLD", "2": "COMBO"}
MODES = {"AUTO": "AUTO", **{f"{size}K": f"{size}k" for size in (1, 2, 8, 16, 32)}}
GUARDS = {name: name for name in "AUTO 1/4 1/8 1/16 1/32 1/128 19/128 19/256".split()}
HIERARCHIES = {name: name for name in "AUTO NONE 1 2 4".split()}
WIDTHS = {
    **{"AUTO": "AUTO", "1712000": "1.712MHz"},
    **{f"{size}000000": f"{size}MHz" for size in (5, 6, 7, 8, 10)},
}
POSITION = re.compile(r"-(\d{1,3}(?:\.\d)?)([EW])$")

FOUND, IDLE = 1, 0  # what TVHeadend says about the search of a mux


class Tvheadend(System):
    name = "tvheadend"
    program = "tvheadend"
    start = f"{PROGRAM} start"
    stop = f"{PROGRAM} stop"

    def versions(self, ask):
        found = re.search(r"version (\S+)", ask("tvheadend --version"))
        return {"version": found[1]} if found else {}


@dataclass
class Listed:
    """What is in a list, in the words of TVHeadend."""

    kind: str = ""  # dvbs, dvbc or dvbt
    muxes: list = field(default_factory=list)
    refused: list = field(default_factory=list)
    adjusted: list = field(default_factory=list)


@dataclass(frozen=True)
class Loaded:
    """What TVHeadend made of the lists. It calls a transponder a mux."""

    muxes: list  # what it has now
    refused: list  # transponders that it cannot have: "NAME, line NUMBER: WHY"
    adjusted: list  # values that it has no word for, and what became of them
    left_out: list  # muxes from the lists that it does not have
    changed: list  # muxes that are different from the lists


@dataclass(frozen=True, order=True)
class Channel:
    name: str
    service: int
    transport: int
    network: int


@dataclass(frozen=True, order=True)
class Programme:
    """An event in the guide. The times are seconds since 1970."""

    channel: str
    start: int
    stop: int
    title: str


@dataclass(frozen=True)
class Scanned:
    """What TVHeadend found when it searched."""

    channels: list  # Channel, by name
    silent: list  # names of the muxes without a signal


# Lists


def read_list(text):
    """Return what is in a list in the format of dvbv5, as `Listed`."""
    blocks = []
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, equals, value = map(str.strip, line.partition("="))
        if line.startswith("[") and line.endswith("]"):
            blocks.append((number, {}))
        elif equals and blocks:
            blocks[-1][1][name.upper()] = value.upper()
        else:
            raise ValueError(f"line {number} is not in the format of dvbv5")
    if not blocks:
        raise ValueError("there are no transponders in this list")
    found, kinds = Listed(), set()
    for number, block in blocks:
        try:
            kind, mux, adjusted = convert(block)
        except ValueError as error:
            found.refused.append(f"line {number}: {error}")
            continue
        kinds.add(kind)
        found.muxes.append(mux)
        found.adjusted += [f"line {number}: {what}" for what in adjusted]
    if len(kinds) > 1:
        raise ValueError(f"a list is for one kind of network, not {', '.join(sorted(kinds))}")
    found.kind = "".join(kinds)
    return found


def convert(block):
    """Return the kind of network, the mux, and what had to be another value."""
    adjusted = []

    def number(name, default=None):
        value = block.get(name)
        if value is None:
            if default is None:
                raise ValueError(f"no {name}")
            return default
        if not value.isascii() or not value.isdigit():
            raise ValueError(f"{name} = {value}")
        return int(value)

    def word(name, words, default="AUTO", instead=None):
        value = block.get(name, default)
        if value in words:
            return words[value]
        if instead is None:
            raise ValueError(f"{name} = {value}")
        adjusted.append(f"{name} = {value} became {instead}")
        return instead

    system = block.get("DELIVERY_SYSTEM")
    if system not in KINDS:
        raise ValueError(f"DELIVERY_SYSTEM = {system}")
    kind = KINDS[system]
    mux = {"delsys": SYSTEMS[system], "frequency": number("FREQUENCY")}
    if kind == "dvbt":
        mux |= {
            "bandwidth": word("BANDWIDTH_HZ", WIDTHS),
            "constellation": word("MODULATION", AERIAL, "QAM/AUTO"),
            "transmission_mode": word("TRANSMISSION_MODE", MODES, instead="AUTO"),
            "guard_interval": word("GUARD_INTERVAL", GUARDS, instead="AUTO"),
            "hierarchy": word("HIERARCHY", HIERARCHIES, instead="AUTO"),
            "fec_hi": word("CODE_RATE_HP", FECS, instead="AUTO"),
            "fec_lo": word("CODE_RATE_LP", FECS, instead="AUTO"),
            "plp_id": number("STREAM_ID", -1),
        }
        return kind, mux, adjusted
    mux["symbolrate"] = number("SYMBOL_RATE")
    if kind == "dvbc":
        mux["constellation"] = word("MODULATION", QAM, "QAM/AUTO")
        mux["fec"] = word("INNER_FEC", FECS, instead="AUTO")
        return kind, mux, adjusted
    sides = {name: name[0] for name in ("HORIZONTAL", "VERTICAL", "LEFT", "RIGHT")}
    mux |= {
        "polarisation": word("POLARIZATION", sides, ""),
        "modulation": word("MODULATION", SATELLITE, "AUTO" if system == "DVBS2" else "QPSK"),
        "fec": word("INNER_FEC", FECS, instead="AUTO"),
        "stream_id": number("STREAM_ID", -1),
        "pls_mode": word("PLS_MODE", PLS, "1" if "PLS_CODE" in block else "0"),
        "pls_code": number("PLS_CODE", 1),
    }
    return kind, mux, adjusted


def position_of(name):
    """Return the position at the end of a name, such as 19.2E, or None."""
    found = POSITION.search(name)
    return found and f"{float(found[1])}{found[2]}"


def compare(wanted, muxes):
    """Return (muxes, left_out, changed), with only the values that a list has."""
    names = {name for mux in wanted for name in mux}
    muxes = [{name: mux[name] for name in mux if name in names} for mux in muxes]
    return muxes, less(wanted, muxes), less(muxes, wanted)


def less(some, others):
    """Return `some` without `others`. What is there twice has to be in both twice."""

    def key(mux):
        return tuple(sorted(mux.items()))

    left, result = Counter(map(key, others)), []
    for mux in some:
        if left[key(mux)]:
            left[key(mux)] -= 1
        else:
            result.append(mux)
    return result


class TvheadendPlace(ContainerPlace):
    system = Tvheadend()
    settings = {**ContainerPlace.settings, "satip": str}  # the description of a real server
    title = "TVHeadend"
    recipe = "docker/services/tvheadend"
    log = "/tmp/tvheadend.log"
    limit = LIMIT

    def __init__(self, device):
        super().__init__(device)
        self._order = []  # the names of the lists
        self.satip = device.settings.get("satip")
        address = urlsplit(self.satip or "http://none")
        if address.scheme not in ("http", "https") or not address.hostname:
            raise ConfigError(
                f"devices.{device.name}.settings.satip",
                "must be the address of the description of a SAT>IP server, http://...",
            )

    def start_with(self):
        if not self.satip:
            return super().start_with()
        return (*PROGRAM.split(), "serve", self.satip), ["--network=bridge"]

    def stop_program(self):
        """Stop TVHeadend in the usual way. Harmless when it does not run."""
        self._control(self.system.stop, "did not stop")

    def start_program(self):
        """Start TVHeadend, and wait until it answers. It keeps what it has."""
        self._control(self.system.start, "did not start")

    def restart(self):
        self.stop_program()
        self.start_program()

    def _control(self, script, problem):
        done = self.run(["sh", "-c", script], LIMIT)
        if done.code:
            raise ProgramError(f"TVHeadend {problem}: {done.stderr.strip()}")

    # Its API

    def ask_all(self, calls):
        """Make calls to the API, each as (path, {field: value}), and return the answers."""
        question = json.dumps([[path, fields] for path, fields in calls]).encode()
        done = self.execute([*PROGRAM.split(), "ask"], LIMIT, input=question)
        if done.returncode:
            raise ProgramError(done.stderr.decode(errors="replace").strip())
        return json.loads(done.stdout)

    def ask(self, path, **fields):
        """Make one call to the API of TVHeadend, such as "serverinfo", and return the answer."""
        return self.ask_all([(path, fields)])[0]

    def rows(self, path, **fields):
        """Return all rows of a table, such as "mpegts/mux/grid"."""
        return self.ask(path, start=0, limit=ALL, **fields)["entries"]

    def muxes(self):
        # Without `hidemode` a mux of a network that is off is not in the answer.
        return self.rows("mpegts/mux/grid", hidemode="none")

    # Lists

    def load(self, *lists):
        """Give TVHeadend these lists instead of the networks it has, as `Loaded`.

        A list is a path on this computer to a file in the format of dvbv5. Each becomes a
        network with the name of the file. Nothing is searched yet.
        """
        if not lists:
            raise ValueError("give at least one list")
        found = {}
        for path in map(Path, lists):
            if path.name in found:
                raise ValueError(f"more than one list has the name {path.name}")
            found[path.name] = read_list(path.read_text(encoding="utf-8"))
        old = [row["uuid"] for row in self.rows("mpegts/network/grid")]
        if old:
            self.ask("idnode/delete", uuid=old)
        self._order = list(found)
        usable = {name: listed for name, listed in found.items() if listed.muxes}
        made = self.ask_all(
            (
                "mpegts/network/create",
                {
                    "class": f"dvb_network_{listed.kind}",
                    "conf": {
                        "networkname": name,
                        "autodiscovery": 0,  # only what is in the list
                        "skipinitscan": True,
                        **({"orbital_pos": position_of(name)} if position_of(name) else {}),
                    },
                },
            )
            for name, listed in usable.items()
        )
        self.ask_all(
            ("mpegts/network/mux_create", {"uuid": network["uuid"], "conf": mux})
            for network, listed in zip(made, usable.values(), strict=True)
            for mux in listed.muxes
        )
        wanted = [mux for listed in usable.values() for mux in listed.muxes]
        muxes, left_out, changed = compare(wanted, self.muxes())
        return Loaded(
            muxes,
            [f"{name}, {what}" for name, listed in found.items() for what in listed.refused],
            [f"{name}, {what}" for name, listed in found.items() for what in listed.adjusted],
            left_out,
            changed,
        )

    def channels(self):
        """Return the channels that TVHeadend has now, each as `Channel`, by name."""
        muxes = {mux["uuid"]: mux for mux in self.muxes()}
        services = {row["uuid"]: row for row in self.rows("mpegts/service/grid", hidemode="none")}
        found = []
        for row in self.rows("channel/grid"):
            for uuid in row["services"]:
                mux = muxes[services[uuid]["multiplex_uuid"]]
                found.append(Channel(row["name"], services[uuid]["sid"], mux["tsid"], mux["onid"]))
        return sorted(found)

    # With a signal

    def tuners(self):
        """Return {kind of network: the tuner of the SAT>IP server for it}."""
        found = {}
        listed = self.ask("idnode/load", **{"class": "satip_frontend"}, enum=1)["entries"]
        details = self.ask_all(("idnode/load", {"uuid": row["key"]}) for row in listed)
        for row, about in zip(listed, details, strict=True):
            kind = about["entries"][0]["class"].removeprefix("satip_frontend_")
            found.setdefault(kind, row["key"])
        return found

    def scan(self, limit=None, sources=None):
        """Search all networks, make a channel of all that is found, and return `Scanned`.

        limit     seconds; without it, 30 and another 15 for every mux
        sources   {position: number} says which satellite of the server a position is, such as
                  {"19.2E": 1}. Without it they are numbered as the lists were given.
        """
        networks = self._networks()
        if not networks:
            raise ValueError("there is nothing to search; give it a list first, with `load`")
        wait_until(self.tuners, LIMIT, "the tuners of the SAT>IP server")
        self._connect(networks, self.tuners(), sources)
        muxes = self.muxes()
        self.ask("mpegts/network/scan", uuid=[row["uuid"] for row in networks])

        def ready():
            return all(mux["scan_state"] == IDLE and mux["scan_result"] for mux in self.muxes())

        wait_until(ready, limit or 30 + 15 * len(muxes), "TVHeadend to search", interval=1)
        self._map()
        silent = [mux["name"] for mux in self.muxes() if mux["scan_result"] != FOUND]
        return Scanned(self.channels(), sorted(silent))

    def _networks(self):
        """Return the networks in the order in which they were made, with their kind."""
        rows = self.rows("mpegts/network/grid")
        about = self.ask_all(("idnode/load", {"uuid": row["uuid"]}) for row in rows)
        for row, answer in zip(rows, about, strict=True):
            row["kind"] = answer["entries"][0]["class"].removeprefix("dvb_network_")
        return sorted(rows, key=lambda row: self._order.index(row["networkname"]))

    def _connect(self, networks, tuners, sources):
        """Say which tuner is for which network, and turn those on."""
        by_kind = {}
        for row in networks:
            by_kind.setdefault(row["kind"], []).append(row)
        for kind, rows in by_kind.items():
            if kind not in tuners:
                raise ProgramError(f"the SAT>IP server has no tuner for {kind}")
            change = {"uuid": tuners[kind], "enabled": True}
            if kind != "dvbs":
                change["networks"] = [row["uuid"] for row in rows]
            self.ask("idnode/save", node=[change])
            if kind != "dvbs":
                continue
            numbers = {}
            for number, row in enumerate(rows, 1):
                if sources is not None:
                    position = position_of(row["networkname"])
                    if position not in sources:
                        raise ValueError(f"`sources` does not have {position}")
                    number = sources[position]
                numbers.setdefault(number, []).append(row["uuid"])
            self._point(numbers)

    def _point(self, numbers):
        """Give each satellite of the server its networks, as {number: [uuid, ...]}."""
        rows = self.ask("idnode/load", **{"class": "satip_satconf"})["entries"]
        for row in rows:
            values = {each["id"]: each.get("value") for each in row["params"]}
            mine = numbers.pop(values["position"], [])
            self.ask(
                "idnode/save", node=[{"uuid": row["uuid"], "enabled": bool(mine), "networks": mine}]
            )
        if numbers:
            raise ValueError(f"TVHeadend has no satellite {', '.join(map(str, numbers))} here")

    def _map(self):
        """Make a channel of every service. TVHeadend first looks whether each can be seen."""
        rows = self.rows("mpegts/service/grid")
        if not rows:
            return
        node = {"services": [row["uuid"] for row in rows], "encrypted": True}
        node |= dict.fromkeys(("type_tags", "provider_tags", "network_tags"), False)
        self.ask("service/mapper/save", node=node)

        def done():
            state = self.ask("service/mapper/status")
            have = {uuid for row in self.rows("channel/grid") for uuid in row["services"]}
            mapped = len(have & set(node["services"])) == len(rows)
            return mapped or state["ok"] + state["fail"] + state["ignore"] >= len(rows)

        wait_until(done, 30 + 15 * len(rows), "TVHeadend to make channels", interval=0.5)

    def guide(self, seconds=30, limit=None):
        """Collect the guide, and return its events as `Programme`, by channel and time.

        seconds   how long to listen to each mux with a signal, at least 30
        """
        there = [mux for mux in self.muxes() if mux["scan_result"] == FOUND]
        if there:
            self.ask("epggrab/config/save", node={"ota_timeout": seconds})
            self.ask("epggrab/ota/trigger", trigger=1)
            seen = []

            def done():
                rows = self.rows("status/subscriptions")
                seen.append(any(row.get("title") == "epggrab" for row in rows))
                # Between two muxes there is a moment without.
                return True in seen and seen[-5:] == [False] * 5

            wait = limit or 60 + (seconds + 10) * len(there)
            wait_until(done, wait, "TVHeadend to collect the guide", interval=1)
        return sorted(
            Programme(row["channelName"], row["start"], row["stop"], row["title"])
            for row in self.rows("epg/events/grid")
        )
