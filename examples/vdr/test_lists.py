# SPDX-License-Identifier: GPL-2.0-or-later
"""Does VDR take the lists of every country, and is the second time the same?"""

import os
from pathlib import Path

import pytest

from dvb_testfarm.services.vdr import by_country

# Your own lists: VDR_LISTS=/path/to/lists pytest
LISTS = by_country(os.environ.get("VDR_LISTS") or Path(__file__).parent / "lists")


@pytest.mark.dut("system=vdr", impact="reversible")
@pytest.mark.parametrize("country", LISTS)
def test_lists_of_a_country(dut, country):
    first = dut.load(*LISTS[country])

    assert first.channels
    assert first.refused == []
    assert first.changed == []
    assert dut.load(*LISTS[country]) == first
