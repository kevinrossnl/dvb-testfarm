# SPDX-License-Identifier: GPL-2.0-or-later
"""The plugin of the user at the places `pc` and `image`, with a docker that only pretends."""

import sys

import pytest
from image.conftest import Image
from pc.conftest import BUILD

from .conftest import HOME, device, write_devices

PLUGIN = f'dut.run(["cat", "{HOME}/plugin.py"]).stdout'


class Place:
    def __init__(self, kind, farm, repository, settings):
        self.kind, self.farm, self.repository, self.fixed = kind, farm, repository, settings
        self.settings()

    def settings(self, **settings):
        mine = device(self.kind, self.repository, **self.fixed, **settings)
        write_devices(self.farm.path, mine=mine)

    def run(self, test, *options):
        return self.farm.run(test, "--dut-impact=reversible", *options)


@pytest.fixture(params=["pc", "image"])
def place(request, pytester, monkeypatch, repository):
    if request.param == "pc":
        farm = request.getfixturevalue("pc")
        settings = {"builds": [BUILD], "name": "example"}
    else:
        if sys.platform == "win32":
            pytest.skip("the pretended docker needs a POSIX system")
        farm = Image(pytester, monkeypatch)
        settings = {"file": str(farm.file), "name": "example"}
    return Place(request.param, farm, repository, settings)


def test_the_plugin_is_there_in_every_test(place):
    commit = place.repository.commit(plugin="one")

    result = place.run(
        f"""
def test_without_a_mark(dut):
    assert {PLUGIN} == "one"

@pytest.mark.dut("plugin")
def test_with_a_mark(dut):
    assert {PLUGIN} == "two", "shows the log"
"""
    )

    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines_random([f"plugin: {commit}", f"plugin.commit: {commit}"])


def test_without_a_plugin(place):
    place.settings(plugin=None, plugin_at=None)

    result = place.run(
        "@pytest.mark.dut('plugin')\ndef test_it(dut): pass\n"
        "@pytest.mark.dut('plugin.commit=1234567')\ndef test_commit(dut): pass\n",
        "-rs",
    )

    result.assert_outcomes(skipped=2)
    result.stdout.fnmatch_lines(["*does not offer plugin"])


def test_a_plugin_that_cannot_be_read_is_no_result(place):
    result = place.run("def test_it(dut): pass\n")

    result.stdout.fnmatch_lines(["*test_it: error: settings.plugin: cannot read *"])
    assert place.farm.containers == []


def test_replay(place):
    before = place.repository.commit(plugin="one")
    after = place.repository.commit(plugin="two")
    place.repository.write(plugin="three")  # what is not in git does not count here
    test = place.farm.pytester.makepyfile(f"def test_it(dut):\n    assert {PLUGIN} == 'two'\n")

    result = place.farm.pytester.run(
        *(sys.executable, "-m", "dvb_testfarm.replay", f"plugin.commit={after[:10]}", test),
        *("--dut-repeat=0", "--dut-impact=reversible"),
    )

    assert result.ret == 0
    result.stdout.fnmatch_lines(
        [f"*::test_it  failed at {before[:12]}  passed at {after[:12]}", "PROVEN*"]
    )
