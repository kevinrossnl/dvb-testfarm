# SPDX-License-Identifier: GPL-2.0-or-later
"""An option and its value, with and without `=`, and a round without devices.yaml."""

import pytest

from dvb_testfarm import options

TEST = """
@pytest.mark.dut(impact="safe")
def test_it(dut): pass
"""


@pytest.fixture
def elsewhere(farm):
    """A project in a folder, with a folder for the report next to it."""
    farm.device("desk")
    project, out = farm.pytester.mkdir("project"), farm.pytester.mkdir("out")
    (farm.path / "devices.yaml").rename(project / "devices.yaml")
    (project / "pytest.ini").write_text("[pytest]\nmarkers = mine: only this project has it\n")
    (project / "test_it.py").write_text("import pytest\n" + TEST)
    farm.pytester._monkeypatch.chdir(project)
    return out


@pytest.mark.parametrize("form", ["--dut-report={}", "--dut-report {}"])
def test_both_forms_do_the_same(farm, elsewhere, form):
    result = farm.pytester.runpytest_subprocess("--dut=desk", *form.format(elsewhere).split())

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["rootdir: */project", "configfile: pytest.ini"])
    assert (elsewhere / "report.html").exists()


def test_in_the_environment(farm, elsewhere):
    farm.setenv("PYTEST_ADDOPTS", f"-v --dut-report '{elsewhere}'")

    result = farm.pytester.runpytest_subprocess()

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["rootdir: */project", "configfile: pytest.ini"])


def test_a_replay_gets_its_own_words_again(farm, elsewhere):
    result = farm.pytester.run(
        *farm.pytester._getpytestargs()[:1],
        *("-m", "dvb_testfarm.replay", "102bb5737b", "--dut-report", str(elsewhere)),
    )

    result.stdout.fnmatch_lines(["rootdir: */project", "Replay of 102bb5737b"])


@pytest.mark.parametrize("option", ["--dut=desk", "--dut-report=out", "--dut-need=tuners>=2"])
def test_no_file_with_devices(farm, option):
    result = farm.run(TEST, option)

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    name = option.partition("=")[0]
    result.stderr.fnmatch_lines([f"ERROR: {name}: there is no devices.yaml in {farm.path},*"])


def test_no_file_and_no_option(farm):
    farm.run(TEST, "--dut-impact=safe").assert_outcomes(skipped=1)


def test_only_a_path_that_is_there_is_joined(tmp_path):
    (tmp_path / "out").mkdir()

    def joined(text):
        return " ".join(options.joined(text.split(), tmp_path))

    assert joined("--dut-report out -x") == "--dut-report=out -x"
    assert joined("--services-name out") == "--services-name=out"
    for same in (
        "--dut-report new",
        "--dut-report=out out",
        "--dut-if-changed out",
        "--junitxml out",
        "--dut",
        "-- --dut out",
    ):
        assert joined(same) == same


def test_every_option_is_known(pytestconfig):
    """A new option without a value has to be in FLAGS."""
    ours = [
        action
        for action in pytestconfig._parser.optparser._actions
        if any(name.startswith(options.OURS) for name in action.option_strings)
    ]
    assert len(ours) > 10
    flags = {action.option_strings[0] for action in ours if action.nargs == 0}
    assert flags == set(options.FLAGS)
