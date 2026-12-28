# SPDX-License-Identifier: GPL-2.0-or-later
"""Put a transport stream on air for the pretended tuners of enigma2 on the pc.

Ask for them with the need `pretend-tuner`; docs/stream.md explains them.
"""

import json
from dataclasses import dataclass, field

from ..outcome import NoResult, Reason
from ..wait import wait_until

LISTS = "/etc/tuxbox"
SETTINGS = "/etc/enigma2/settings"
FOLDER = "/opt/dvb-testfarm/pretend-tuner"
SATELLITE, CABLE, TERRESTRIAL = range(3)  # the numbers of the tuners
POSITION = 100  # of the pretended satellite, in 0.1 degree east


# What enigma2 asks of a driver, by the numbers of linux/dvb/frontend.h.
GENERATION, MODULATION, BANDWIDTH, FEC, FEC_HP, STREAM, PLS = 17, 4, 5, 9, 36, 42, 70
GENERATIONS = {"dvb-s": {1: 5, 2: 6}, "dvb-t": {1: 3, 2: 16}}
MODULATIONS = {
    **{"qpsk": 0, "16qam": 1, "32qam": 2, "64qam": 3, "128qam": 4, "256qam": 5},
    **{"8psk": 9, "16apsk": 10, "32apsk": 11},
}
FECS = {
    **{"1/2": 1, "2/3": 2, "3/4": 3, "4/5": 4, "5/6": 5, "6/7": 6, "7/8": 7, "8/9": 8},
    **{"3/5": 10, "9/10": 11},
}
MODULATION_AUTO, FEC_AUTO, NO_STREAM = 6, 9, 0xFFFFFFFF


def exactly(system, strict):
    """Translate `strict` to [[property, [values that give a lock]], ...]."""
    known = {
        "dvb-s": ("generation", "modulation", "fec", "stream", "pls"),
        "dvb-c": ("modulation", "fec"),
        "dvb-t": ("generation", "modulation", "fec", "bandwidth", "plp"),
    }[system]
    result = []
    for name, value in strict.items():
        if name not in known:
            raise ValueError(f"strict: unknown for {system}: {name}; known: {', '.join(known)}")
        numbers = {
            "generation": GENERATIONS.get(system),
            "modulation": MODULATIONS,
            "fec": FECS,
        }.get(name)
        if numbers is not None:
            if value not in numbers:
                choices = ", ".join(map(str, numbers))
                raise ValueError(f"strict: {name} must be one of {choices}")
            value = numbers[value]
        if name == "generation":
            result.append([GENERATION, [value]])
        elif name == "modulation":
            # Only the drivers for cable and antenna can find it out by themselves.
            result.append([MODULATION, [value] + [MODULATION_AUTO] * (system != "dvb-s")])
        elif name == "fec":
            result.append([FEC_HP if system == "dvb-t" else FEC, [value, FEC_AUTO]])
        elif name == "bandwidth":
            result.append([BANDWIDTH, [round(value * 1_000_000), 0]])
        elif name == "pls":
            result.append([PLS, [value]])
        elif value is None:  # an ordinary transponder; DVB-S does not even ask for a stream
            result.append([STREAM, [NO_STREAM, None]])
        else:
            result.append([STREAM, [value]])
    return result


def in_words(properties):
    """Return the numbers that enigma2 asked for, as the words of `strict`."""

    def word(numbers, value):
        return next((name for name, number in numbers.items() if number == value), value)

    asked = {int(name): value for name, value in properties.items()}
    found = {"generation": {5: 1, 6: 2, 3: 1, 16: 2}.get(asked.get(GENERATION))}
    found["modulation"] = word({**MODULATIONS, "auto": MODULATION_AUTO}, asked.get(MODULATION))
    found["fec"] = word({**FECS, "auto": FEC_AUTO}, asked.get(FEC, asked.get(FEC_HP)))
    if BANDWIDTH in asked:
        found["bandwidth"] = asked[BANDWIDTH] / 1_000_000 or "auto"
    if STREAM in asked:
        stream = None if asked[STREAM] == NO_STREAM else asked[STREAM]
        found["plp" if asked.get(GENERATION) == 16 else "stream"] = stream
    if PLS in asked:
        found["pls"] = asked[PLS]
    return {name: value for name, value in found.items() if value is not None or name == "stream"}


@dataclass(frozen=True)
class Transponder:
    """What is on air at one frequency."""

    system: str  # dvb-s, dvb-c or dvb-t; the second generation goes under the same name
    frequency: int  # kHz
    data: bytes  # a transport stream
    rate: int  # its speed, in bits per second
    polarisation: str | None = None  # h or v
    symbol_rate: int | None = None  # any, when it is not given
    lock_delay: float = 0.1  # seconds between tuning and a lock
    strict: dict = field(default_factory=dict, hash=False)  # what has to be right as well

    @property
    def tuner(self):
        return {"dvb-s": SATELLITE, "dvb-c": CABLE, "dvb-t": TERRESTRIAL}[self.system]


CHOSEN = """
from enigma import (
    eDVBFrontendParametersCable, eDVBFrontendParametersSatellite,
    eDVBFrontendParametersTerrestrial,
)

transponders = []
for system, frequency, vertical, symbol_rate in {transponders!r}:
    if system == "dvb-s":
        each = eDVBFrontendParametersSatellite()
        each.polarisation = each.Polarisation_Vertical if vertical else each.Polarisation_Horizontal
        each.frequency, each.symbol_rate = frequency, symbol_rate
        each.orbital_position = {position}
        each.system, each.modulation = each.System_DVB_S2, each.Modulation_8PSK
        each.fec, each.inversion = each.FEC_Auto, each.Inversion_Unknown
        each.rolloff, each.pilot = each.RollOff_alpha_0_35, each.Pilot_Unknown
        each.is_id, each.pls_mode, each.pls_code = each.No_Stream_Id_Filter, each.PLS_Gold, 0
        each.t2mi_plp_id, each.t2mi_pid = each.No_T2MI_PLP_Id, each.T2MI_Default_Pid
    elif system == "dvb-c":
        each = eDVBFrontendParametersCable()
        each.frequency, each.symbol_rate = frequency, symbol_rate
        each.modulation, each.fec_inner = each.Modulation_QAM64, each.FEC_Auto
        each.inversion = each.Inversion_Unknown
    else:
        each = eDVBFrontendParametersTerrestrial()
        each.frequency, each.bandwidth = frequency * 1000, 8000000
        each.system, each.plp_id = each.System_DVB_T_T2, 0
        each.modulation = each.Modulation_Auto
        each.code_rate_HP = each.code_rate_LP = each.FEC_Auto
        each.transmission_mode = each.TransmissionMode_Auto
        each.guard_interval = each.GuardInterval_Auto
        each.hierarchy, each.inversion = each.Hierarchy_Auto, each.Inversion_Unknown
    transponders.append(each)
"""

# The functions that the search screens of enigma2 use themselves.
LISTED = """
from Components.NimManager import nimmanager
from Screens import ScanSetup

transponders = []
if {system!r} == "dvb-s":
    ScanSetup.getInitialTransponderList(transponders, {position})
elif {system!r} == "dvb-c":
    ScanSetup.getInitialCableTransponderList(transponders, {tuner})
else:
    region = {region!r} or nimmanager.getTerrestrialDescription({tuner})
    ScanSetup.getInitialTerrestrialTransponderList(transponders, region)
result = len(transponders)
"""

SCAN = """
from enigma import eComponentScan
from Screens.ServiceScan import ServiceScan

flags = {network_search} and eComponentScan.scanNetworkSearch
session.dvb_testfarm_scan = session.open(
    ServiceScan, [dict(transponders=transponders, feid={tuner}, flags=flags, networkid=0)]
)
"""

# How far the search is. In OpenPLi and OpenViX a part of the screen knows that, and
# that part comes a moment after the screen itself.
SCANNED = """
screen = session.dvb_testfarm_scan
if hasattr(screen, "serviceList"):
    states = {screen.DONE: "done", screen.ERROR: "error"}
    result = [states.get(screen.state), screen.serviceList]
elif "scan" in screen:
    scan = screen["scan"]
    states = {scan.Done: "done", scan.Error: "error"}
    result = [states.get(scan.state), screen["servicelist"].list]
else:
    result = [None, []]
"""


def rate_of(data):
    """Return the speed of a transport stream in bits per second, from its own clock."""
    clocks = {}
    for at in range(0, len(data) - 187, 188):
        packet = data[at : at + 188]
        if packet[0] != 0x47:
            raise ValueError("not a transport stream of whole packets of 188 bytes")
        if packet[3] & 0x20 and packet[4] >= 7 and packet[5] & 0x10:
            pid = (packet[1] & 0x1F) << 8 | packet[2]
            ticks = int.from_bytes(packet[6:12], "big")
            clocks.setdefault(pid, []).append((at, (ticks >> 15) * 300 + (ticks & 0x1FF)))
    for found in clocks.values():
        (first, start), (last, end) = found[0], found[-1]
        if end > start:
            return round((last - first) * 8 * 27_000_000 / (end - start))
    raise ValueError("a transport stream without a clock (PCR)")


class PretendTuner:
    def __init__(self, dut):
        self.dut = dut
        self.count = 0

    def ask(self, **question):
        self.dut.write(f"{FOLDER}/question", json.dumps(question).encode())
        done = self.dut.run(["sh", "-c", f"python3 {FOLDER}/tuner.py ask <{FOLDER}/question"])
        if done.code:
            raise NoResult(Reason.ERROR, f"the pretended tuner does not answer: {done.stderr}")
        answer = json.loads(done.stdout)
        if "error" in answer:
            raise ValueError(answer["error"])
        return answer

    def on_air(self, *transponders):
        """Replace everything that is on air."""
        listed = []
        for each in transponders:
            self.count += 1
            path = f"{FOLDER}/{self.count}.ts"
            self.dut.write(path, each.data)
            listed.append(
                {
                    "system": each.system,
                    "frequency": each.frequency,
                    "polarisation": each.polarisation,
                    "symbol_rate": each.symbol_rate,
                    "lock_delay": each.lock_delay,
                    "exactly": exactly(each.system, each.strict),
                    "rate": each.rate,
                    "file": path,
                }
            )
        self.ask(on_air=listed)

    def signal(self, on, tuner=SATELLITE):
        """Take the signal of a tuner away, or give it back."""
        self.ask(signal=on, tuner=tuner)

    def asked(self):
        """Return what enigma2 asked of the tuners, in order.

        `details` holds the rest of what it asked for, in the words of `strict`.
        """
        found = self.ask(asked=True)["asked"]
        for each in found:
            if "properties" in each:
                each["details"] = in_words(each.pop("properties"))
        return found

    def play(self, reference):
        """Change to a channel. There is no picture and no sound."""
        self.dut.python(
            "from enigma import eServiceReference\n"
            f"session.nav.playService(eServiceReference({reference!r}))"
        )

    def locked(self):
        """Tell whether enigma2 says that the current channel has a signal."""
        return self.dut.python(
            "from enigma import iFrontendInformation\n"
            "service = session.nav.getCurrentService()\n"
            "info = service and service.frontendInfo()\n"
            "result = bool(info and info.getFrontendInfo(iFrontendInformation.lockState))"
        )

    def events(self, reference):
        """Return what the EPG of enigma2 has for a channel: [(start, seconds, title)]."""
        found = self.dut.python(
            "from enigma import eEPGCache\n"
            f"wanted = ['BDT', ({reference!r}, 0, -1, -1)]\n"
            "result = eEPGCache.getInstance().lookupEvent(wanted)"
        )
        return [tuple(each) for each in found or []]

    def scan(self, *transponders, network_search=False, limit=60):
        """Let enigma2 search, with its own screen; return [(name, reference)]."""
        wanted = [
            (each.system, each.frequency, each.polarisation == "v", each.symbol_rate or 22000000)
            for each in transponders
        ]
        chosen = CHOSEN.format(transponders=wanted, position=POSITION)
        return self._search(chosen, transponders[0].tuner, network_search, limit)

    # The lists of enigma2 itself

    def use_lists(self, satellites=None, cables=None, terrestrial=None, position=None):
        """Give enigma2 other lists, as bytes, and restart it so that it reads them.

        position    where the dish points, in 0.1 degree east (192 is 19.2E, -8 is 0.8W)
        """
        lists = {"satellites": satellites, "cables": cables, "terrestrial": terrestrial}
        self.dut.stop_enigma2()  # it would write its own settings over ours
        for name, content in lists.items():
            if content is not None:
                self.dut.write(f"{LISTS}/{name}.xml", content)
        if position is not None:
            # The second name is that of OpenPLi and OpenViX.
            names = (b"config.Nims.0.dvbs.diseqcA=", b"config.Nims.0.diseqcA=")
            old = self.dut.read(SETTINGS).splitlines()
            lines = [line for line in old if not line.startswith(names)]
            lines += [name + str(position % 3600).encode() for name in names]
            self.dut.write(SETTINGS, b"\n".join(lines) + b"\n")
        self.dut.start_enigma2()

    def scan_list(self, system, position=POSITION, region=None, network_search=False, limit=120):
        """Let enigma2 search with its own list, as its search screens do.

        position    for dvb-s: which satellite of the list
        region      for dvb-t: which part of the list; by default the one in the settings

        Return [(name, reference)]. For dvb-c the list is that of the provider in the
        settings; without a choice that is the first one.
        """
        tuner = {"dvb-s": SATELLITE, "dvb-c": CABLE, "dvb-t": TERRESTRIAL}[system]
        listed = LISTED.format(system=system, position=position % 3600, region=region, tuner=tuner)
        if not self.dut.python(listed):
            where = {"dvb-s": f" at {position % 3600}", "dvb-t": f" in {region}" * bool(region)}
            raise AssertionError(
                f"the list of enigma2 has no transponders for {system}{where.get(system, '')}"
            )
        return self._search(listed, tuner, network_search, limit)

    def _search(self, choice, tuner, network_search, limit):
        """Search the `transponders` that the Python in `choice` makes."""
        self.dut.python(choice + SCAN.format(network_search=network_search, tuner=tuner))
        wait_until(lambda: self.dut.python(SCANNED)[0], limit, "the search")
        state, found = self.dut.python(f"{SCANNED}\nscreen.close(); del session.dvb_testfarm_scan")
        if state != "done":
            raise AssertionError("enigma2 reports an error while searching")
        return [tuple(each) for each in found]
