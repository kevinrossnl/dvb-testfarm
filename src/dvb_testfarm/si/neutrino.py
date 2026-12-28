# SPDX-License-Identifier: GPL-2.0-or-later
"""The lists that Neutrino searches with: satellites.xml, cables.xml and terrestrial.xml.

They look like those of enigma2, but several numbers mean something else. This reads them as
`CServiceManager::ParseSatTransponders` of Neutrino does, and refuses what that takes wrongly
without a word.
"""

import xml.etree.ElementTree as ElementTree

from .compare import LIST_FECS
from .tables import POLARISATIONS, position_name

SATELLITE_FECS = {**dict(enumerate(LIST_FECS)), 15: "none"}
SATELLITE_MODULATIONS = dict(enumerate(("auto", "qpsk", "8psk", "8apsk", "16apsk", "32apsk")))
# Of cable and antenna: those of linux/dvb/frontend.h.
FECS = dict(
    enumerate("none 1/2 2/3 3/4 4/5 5/6 6/7 7/8 8/9 auto 3/5 9/10".split()),
)
MODULATIONS = dict(enumerate("qpsk 16qam 32qam 64qam 128qam 256qam auto".split()))
BANDWIDTHS = dict(enumerate((8, 7, 6, "auto", 5, 10, 1.712)))  # MHz

# Neutrino gives these a position that does not exist, 0xF01 to 0xFFF and 0xE11 to 0xEFF, and
# knows by it which kind it is.
MOST = {"cable": 0xFF, "terrestrial": 0xEF}


def number(row, name, default=None):
    value = row.get(name)
    if value is None:
        if default is None:
            raise ValueError(f"a transponder without {name}")
        return default
    return int(value)


def word(row, name, words):
    value = number(row, name, 0)
    if value not in words:
        raise ValueError(f"{name} {value} is not known to Neutrino")
    return words[value]


def satellite(row):
    result = {
        "system": "dvb-s",
        "frequency": number(row, "frequency"),
        "polarisation": word(row, "polarization", dict(enumerate(POLARISATIONS))),
        "symbol_rate": number(row, "symbol_rate"),
        "fec": word(row, "fec_inner", SATELLITE_FECS),
        "generation": word(row, "system", {0: 1, 1: 2}),
        "modulation": word(row, "modulation", SATELLITE_MODULATIONS),
    }
    for ours, theirs in (("stream", "is_id"), ("pls", "pls_code")):
        if value := number(row, theirs, 0):  # 0 is the same as nothing
            result[ours] = value
    return result


def cable(row):
    frequency = number(row, "frequency")
    return {
        "system": "dvb-c",
        "frequency": frequency // 1000 if frequency > 1_000_000 else frequency,
        "symbol_rate": number(row, "symbol_rate"),
        "fec": word(row, "fec_inner", FECS),
        "modulation": word(row, "modulation", MODULATIONS),
    }


def terrestrial(row):
    frequency = number(row, "frequency")
    result = {
        "system": "dvb-t",
        "frequency": frequency if frequency < 1_000_000 else frequency // 1000,
        "generation": 2 if row.get("system") is None else word(row, "system", {0: 1, 1: 2}),
        "bandwidth": word(row, "bandwidth", BANDWIDTHS),
        "modulation": word(row, "constellation", MODULATIONS),
        "fec": word(row, "code_rate_HP", FECS),
    }
    if result["generation"] == 2:
        result["plp"] = number(row, "plp_id", 0)
    return result


KINDS = {
    "satellites": ("sat", satellite),
    "cables": ("cable", cable),
    "locations": ("terrestrial", terrestrial),
}


def read_neutrino_list(source):
    """Return {position or name: [transponder]} of one list, in the words of the tables.

    Of a satellites.xml the keys are positions, as with `read_list`; of the others the names.
    Raise ValueError for what Neutrino would take for something else.
    """
    root = ElementTree.fromstring(source)
    if root.tag not in KINDS:
        raise ValueError(f"not a list of Neutrino: it begins with <{root.tag}>")
    tag, read = KINDS[root.tag]
    entries = root.findall(tag)
    if len(entries) > MOST.get(tag, len(entries)):
        raise ValueError(f"{len(entries)} entries, and Neutrino can have {MOST[tag]}")
    result, names = {}, set()
    for entry in entries:
        name = entry.get("name", "").strip()
        if not name:
            raise ValueError("an entry without a name")
        try:
            if name in names:
                raise ValueError("this name is in the list twice")
            names.add(name)
            rows = [read(row) for row in entry.findall("transponder")]
            key = name
            if tag == "sat":
                key = position_name(int(entry.get("position")))
                if key in result:
                    raise ValueError(
                        f"{key} is in the list twice, and Neutrino keeps only the last one"
                    )
                rows = [{**row, "position": key} for row in rows]
        except ValueError as error:
            raise ValueError(f"{name}: {error}") from None
        result[key] = rows
    return result
