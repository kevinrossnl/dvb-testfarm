# SPDX-License-Identifier: GPL-2.0-or-later
"""Read the service information of a transport stream, and compare it. docs/si.md explains it.

    before = si.read_file("saved.ts")
    after = si.read_file("later.ts")
    assert si.compare(before, after) == []

Service information (SI) is what a broadcaster sends about its own channels: PAT, NIT, SDT and
BAT. What is found does not depend on the order in which it came, so reading twice gives the
same. PMT, EIT and TDT are left out: those are about one channel, or change all the time.

The layout is that of ETSI EN 300 468 and ISO/IEC 13818-1.
"""

from .compare import Difference, WithList, compare, read_list, with_list
from .neutrino import read_neutrino_list
from .tables import Found, from_sections, position_name, read, read_file, sections_in, text

__all__ = [
    "Difference",
    "Found",
    "WithList",
    "compare",
    "from_sections",
    "position_name",
    "read",
    "read_file",
    "read_list",
    "read_neutrino_list",
    "sections_in",
    "text",
    "with_list",
]
