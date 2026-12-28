# SPDX-License-Identifier: GPL-2.0-or-later
"""examples/test_neutrino_lists.py, on a Neutrino that pretends."""

import dataclasses
import json
from pathlib import Path

import pytest

from .conftest import SATELLITES

EXAMPLE = Path(__file__).resolve().parents[2] / "examples/test_neutrino_lists.py"
CONFIG = "var/tuxbox/config"
NEW = SATELLITES.replace("Example East", "Another East &amp; more")
CABLES = """\
<cables><cable name="Example" flags="9"><transponder frequency="156000" symbol_rate="6900000" \
fec_inner="9" modulation="5" system="0" /></cable></cables>
"""


@pytest.fixture
def run(neutrino, config, pytester, monkeypatch):
    def make(**lists):
        folder = pytester.mkdir("lists")
        for name, text in lists.items():
            path = folder / f"{name.replace('_', '/')}.xml"
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)
        monkeypatch.setenv("NEUTRINO_LISTS", str(folder))
        (device,) = config(enable=(), system="neutrino").devices
        fields = {"system": "neutrino", "kind": "receiver", "impact": "reversible"}
        fields |= {"address": device.address, "role": "free", "max_wait": 0}
        fields["settings"] = dataclasses.asdict(device)["settings"]
        pytester.path.joinpath("devices.yaml").write_text(
            json.dumps({"devices": {"test-receiver": fields}})
        )
        pytester.path.joinpath("test_lists.py").write_text(EXAMPLE.read_text(encoding="utf-8"))
        before = {name: data for name, data in neutrino.everything().items() if CONFIG in name}
        result = pytester.runpytest_inprocess("--dut-impact=reversible", "--dut-repeat=0", "-rs")
        after = {name: data for name, data in neutrino.everything().items() if CONFIG in name}
        assert after == before
        return result

    return make


def test_good_lists(run, neutrino):
    result = run(satellites=NEW, cables=CABLES)
    result.assert_outcomes(passed=4, skipped=1)  # there is no terrestrial.xml
    assert neutrino.notes().count("started") > 3


def test_a_country_that_is_not_for_this_receiver(run):
    result = run(terrestrial_xx="<locations><terrestrial/></locations>")
    result.assert_outcomes(failed=1, skipped=3)
    result.stdout.fnmatch_lines(["*ValueError: an entry without a name"])


def test_a_list_without_a_satellite_that_is_set_up(run):
    """Neutrino forgets the dish of that one at its next stop, without a word."""
    west = SATELLITES.index('\t<sat name="Example West')
    result = run(satellites=SATELLITES[:west] + "</satellites>\n")
    result.assert_outcomes(passed=1, failed=1, skipped=2)
    result.stdout.fnmatch_lines(["*AssertionError: Neutrino forgot how to receive 0.8W*"])
