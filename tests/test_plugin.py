# SPDX-License-Identifier: GPL-2.0-or-later
"""The installed package must announce itself to pytest."""

from importlib.metadata import entry_points, version


def test_entry_point_is_registered():
    (entry,) = entry_points(group="pytest11", name="dvb_testfarm")

    assert entry.value == "dvb_testfarm.plugin"


def test_pytest_loads_the_plugin(pytester):
    pytester.makepyfile(
        """
        def test_loaded(pytestconfig):
            assert pytestconfig.pluginmanager.hasplugin("dvb_testfarm")
        """
    )

    result = pytester.runpytest_subprocess()

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines([f"plugins:*dvb-testfarm-{version('dvb-testfarm')}*"])


def test_plugin_can_be_switched_off(pytester):
    pytester.makepyfile(
        """
        def test_not_loaded(pytestconfig):
            assert not pytestconfig.pluginmanager.hasplugin("dvb_testfarm")
        """
    )

    result = pytester.runpytest_subprocess("-p", "no:dvb_testfarm")

    result.assert_outcomes(passed=1)
