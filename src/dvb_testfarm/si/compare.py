# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare what was read with an earlier time, or with a list of transponders."""

import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field

from .tables import POLARISATIONS, position_name

NOTHING = object()
PARAMETERS = ("symbol_rate", "fec", "generation", "modulation", "pls")
# The numbers in a satellites.xml of enigma2.
LIST_FECS = ("auto", "1/2", "2/3", "3/4", "5/6", "7/8", "8/9", "3/5", "4/5", "9/10", "6/7")
LIST_MODULATIONS = ("auto", "qpsk", "8psk", "16qam", "16apsk", "32apsk")


@dataclass(frozen=True)
class Difference:
    table: str
    path: tuple  # where in that table; empty when the table itself is not there
    before: object = None  # None: nothing
    after: object = None

    def __str__(self):
        if not self.path:
            return f"{self.table}: {self.before} -> {self.after}"

        def shown(value):
            return "nothing" if value is None else repr(value)

        where = " ".join(map(str, self.path))
        return f"{self.table}: {where}: {shown(self.before)} -> {shown(self.after)}"


def compare(before, after):
    """Return the differences between two results of `read`, sorted.

    The number of the version does not count: it only says that something changed.
    """
    result = []
    for name in sorted({*before.tables, *after.tables}):
        if name in before.tables and name in after.tables:
            result += inside(name, (), before.tables[name], after.tables[name])
        else:
            states = [
                "there"
                if name in each.tables
                else "not received completely"
                if name in each.incomplete
                else "nothing"
                for each in (before, after)
            ]
            result.append(Difference(name, (), *states))
    return result


def inside(name, path, before, after):
    if isinstance(before, dict) and isinstance(after, dict):
        result = []
        for key in sorted({*before, *after}, key=lambda key: (len(key), key)):
            if path or key != "version":
                one, two = before.get(key), after.get(key)
                result += inside(name, (*path, key), one, two)
        return result
    return [] if before == after else [Difference(name, path, before, after)]


# With a list


def read_list(source):
    """Return {position: [transponder]} of a satellites.xml, in the words of the tables."""
    result = {}
    for satellite in ElementTree.fromstring(source).iter("sat"):
        position = position_name(int(satellite.get("position")))
        rows = result.setdefault(position, [])
        for each in satellite.iter("transponder"):
            row = {
                "system": "dvb-s",
                "position": position,
                "frequency": int(each.get("frequency")),
                "polarisation": POLARISATIONS[int(each.get("polarization"))],
                "symbol_rate": int(each.get("symbol_rate")),
                "fec": LIST_FECS[int(each.get("fec_inner", 0))],
                "generation": int(each.get("system", 0)) + 1,
                "modulation": LIST_MODULATIONS[int(each.get("modulation", 0))],
            }
            for ours, theirs in (("stream", "is_id"), ("pls", "pls_code")):
                if each.get(theirs) is not None:
                    row[ours] = int(each.get(theirs))
            rows.append(row)
    return result


@dataclass
class WithList:
    same: int = 0
    different: list = field(default_factory=list)  # (listed, sent, [names of parameters])
    only_sent: list = field(default_factory=list)
    only_listed: list = field(default_factory=list)


def same_carrier(one, two):
    """Tell whether two rows are about the same signal: there is no room for both.

    Lists and operators round a frequency in their own way, so it may differ by half of the
    width of the signal, and never by more than 2 MHz.
    """
    low, high = sorted((one["symbol_rate"], two["symbol_rate"]))
    return (
        one["polarisation"] == two["polarisation"]
        and one.get("stream") == two.get("stream")
        and high <= 1.5 * low
        and abs(one["frequency"] - two["frequency"]) <= min(2000, low / 2000)
    )


def other_parameters(one, two):
    def differs(name):
        ours, theirs = one.get(name), two.get(name)
        if name == "symbol_rate":
            return abs(ours - theirs) > ours / 200  # these are rounded too
        return ours != theirs and "auto" not in (ours, theirs) and None not in (ours, theirs)

    return [name for name in PARAMETERS if differs(name)]


def with_list(listed, sent):
    """Compare the transponders of a list with those that are sent, for one satellite."""
    pairs = sorted(
        (len(other_parameters(one, two)), abs(one["frequency"] - two["frequency"]), here, there)
        for here, one in enumerate(listed)
        for there, two in enumerate(sent)
        if same_carrier(one, two)
    )
    result, ours, theirs = WithList(), set(), set()
    for _, _, here, there in pairs:
        if here in ours or there in theirs:
            continue
        ours.add(here)
        theirs.add(there)
        if fields := other_parameters(listed[here], sent[there]):
            result.different.append((listed[here], sent[there], fields))
        else:
            result.same += 1
    # The same transponder can be sent more than once, with a slightly other frequency.
    result.only_sent = [
        row
        for there, row in enumerate(sent)
        if there not in theirs and not any(same_carrier(one, row) for one in listed)
    ]
    result.only_listed = [row for here, row in enumerate(listed) if here not in ours]
    return result
