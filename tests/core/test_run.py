# SPDX-License-Identifier: GPL-2.0-or-later
"""Whole runs of pytest, with places that exist in memory only."""

import os
import re
import signal
import subprocess
import sys
import time

import pytest

SAFE = '@pytest.mark.dut(impact="safe")\n'
FREE = {"kind": "tv", "role": "free"}
ROUND = "prepare health versions snapshot logs restore compare release".split()


def steps(farm, name="desk"):
    return [line.removeprefix(f"{name} ") for line in farm.journal if line.startswith(f"{name} ")]


def test_order_of_the_steps(farm):
    farm.device("desk")

    result = farm.run("def test_it(dut):\n    dut.change()\n    assert dut.state == 'changed'\n")

    result.assert_outcomes(passed=1)
    expected = "prepare health versions snapshot change logs restore compare release close"
    assert steps(farm) == expected.split()
    assert farm.cases["it"].outcome == "passed"


def test_what_belongs_to_every_result(farm):
    farm.device("desk", model="example-4k")

    farm.run("def test_good(dut): pass\ndef test_bad(dut): assert not dut\n")

    for name, outcome in (("good", "passed"), ("bad", "failed")):
        properties = farm.cases[name].properties
        assert properties["outcome"] == outcome
        assert properties["place"] == "desk"
        assert properties["kind"] == "fake"
        assert properties["model"] == "example-4k"
        assert properties["commit"] == "0123abc"
        assert properties["image"] == "example 1.0"
        assert "drivers" not in properties


def test_failure_shows_the_place_and_the_device_log(farm):
    farm.device("desk")

    result = farm.run("def test_bad(dut): assert 1 == 2\n")

    result.stdout.fnmatch_lines_random(
        ["*commit: 0123abc*", "*device log enigma2*", "a line in the device log"]
    )


def test_result_per_combination(farm):
    farm.device("desk", properties={"tuners": 2})
    farm.run(
        """
@pytest.mark.parametrize("skin", ["one", "two"])
@pytest.mark.parametrize("tuners", [
    pytest.param(1, marks=pytest.mark.dut("tuners>=1")),
    pytest.param(4, marks=pytest.mark.dut("tuners>=4")),
])
def test_it(dut, skin, tuners):
    assert skin == "one"
"""
    )

    assert {name: case.outcome for name, case in farm.cases.items()} == {
        "it[1-one]": "passed",
        "it[1-two]": "failed",
        "it[4-one]": "skipped",
        "it[4-two]": "skipped",
    }


def test_place_makes_what_the_test_asks_for(farm):
    farm.device("desk")

    farm.run(
        """
@pytest.mark.parametrize("version", [
    pytest.param("before", marks=pytest.mark.dut("enigma2.commit=aaa111")),
    pytest.param("after", marks=pytest.mark.dut("enigma2.commit=bbb222")),
])
def test_it(dut, version): assert version == "after"
"""
    )

    results = [(case.properties["commit"], case.outcome) for case in farm.cases.values()]
    assert results == [("aaa111", "failed"), ("bbb222", "passed")]


# 1. Asking for what is not there


def test_skipped_with_a_readable_reason(farm):
    farm.device("desk")

    result = farm.run("@pytest.mark.dut('tuners>=2')\ndef test_it(dut): pass\n", "-rs")

    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*no place fits this test. desk: does not offer tuners>=2"])
    assert farm.cases["it"].outcome == "skipped"
    assert "does not offer tuners>=2" in farm.cases["it"].reason
    assert farm.journal == []


def test_without_devices_yaml(farm):
    result = farm.run("def test_it(dut): pass\ndef test_plain(): pass\n", "-rs")

    result.assert_outcomes(passed=1, skipped=1)
    result.stdout.fnmatch_lines(["*there are no devices*devices.yaml*"])


# 2. Choosing


def test_choice_by_preference_and_option(farm):
    farm.device("tv", **FREE, labels=["uhd"], properties={"hdmi.capture": True})
    farm.device("desk")
    farm.device("skinned", properties={"skins": True})
    test = """
@pytest.mark.dut(prefer=["skins", "hdmi.capture"], impact="safe")
def test_it(dut): pass
"""

    def place(*options):
        farm.run(test, *options)
        return farm.cases["it"].properties.get("place")

    assert place() == "skinned"
    assert place("--dut=desk") == "desk"
    assert place("--dut=tv") == "tv"
    assert place("--dut-need=receiver") == "tv"
    assert place("--dut-need=skins=true") == "skinned"
    assert place("--dut-label=uhd") is None


def test_unknown_name_on_the_command_line(farm):
    farm.device("desk")

    for option in ("--dut", "--dut-allow-in-use"):
        result = farm.run("def test_it(dut): pass\n", f"{option}=dsk")
        assert result.ret == pytest.ExitCode.USAGE_ERROR
        result.stderr.fnmatch_lines(
            [f"ERROR: {option}: no device dsk in devices.yaml; known: desk"]
        )


# 3. Impact

DISRUPTIVE = """
@pytest.mark.dut("receiver", impact="disruptive", does="Writes another image.")
def test_flash(dut): print("TEST RUNS")
"""


def test_only_safe_tests_by_default(farm):
    farm.device("tv", **FREE, impact="disruptive")
    test = (
        DISRUPTIVE
        + """
@pytest.mark.dut(impact="reversible")
def test_skin(dut): pass
@pytest.mark.dut(impact="safe")
def test_look(dut): pass
def test_silent(dut): pass
"""
    )

    farm.run(test).assert_outcomes(passed=1, skipped=3)
    assert farm.cases["look"].outcome == "passed"
    assert "does not state its impact" in farm.cases["silent"].message

    farm.run(test, "--dut-impact=reversible").assert_outcomes(passed=2, skipped=2)
    farm.run(test, "--dut-impact=disruptive").assert_outcomes(passed=3, skipped=1)
    assert farm.cases["silent"].outcome == "skipped"


@pytest.mark.parametrize("quiet", [(), ("-q", "-q")])
def test_disruptive_test_tells_first_what_it_does(farm, quiet):
    text = "*test_flash is disruptive and starts on tv: Writes another image."
    farm.device("tv", **FREE, impact="disruptive")

    # Nothing failed, so this does not come from a report afterwards.
    result = farm.run(DISRUPTIVE, "--dut-impact=disruptive", *quiet)
    assert farm.cases["flash"].outcome == "passed"
    result.stdout.fnmatch_lines([text])

    # The text comes before the first step.
    farm.device("tv", **FREE, impact="disruptive", script={"prepare": "interrupt"})
    result = farm.run(DISRUPTIVE, "--dut-impact=disruptive", *quiet)
    result.stdout.fnmatch_lines([text])


def test_list_of_disruptive_tests_before_the_first_test(farm):
    farm.device("tv", **FREE, impact="disruptive")

    result = farm.run(DISRUPTIVE, "--dut-impact=disruptive", "--collect-only")

    result.stdout.fnmatch_lines(["disruptive: *test_flash: Writes another image."])
    assert farm.journal == []
    result = farm.run(DISRUPTIVE, "--collect-only")
    result.stdout.no_fnmatch_line("disruptive: *")


# 4. A device in use, or outside its hours


def test_device_in_use(farm):
    farm.device("tv", kind="tv", role="in-use")
    test = SAFE + "def test_it(dut): pass\n"

    farm.run(test, "--dut=tv").assert_outcomes(skipped=1)
    assert "tv: in use" in farm.cases["it"].message
    farm.run(test, "--dut-allow-in-use=tv").assert_outcomes(passed=1)
    farm.run(test, "--dut-allow-in-use", "tv").assert_outcomes(passed=1)


def test_consent_cannot_be_stored(farm):
    farm.device("tv", kind="tv", role="in-use")
    farm.pytester.makeini("[pytest]\naddopts = --dut-allow-in-use=tv\n")

    result = farm.run(SAFE + "def test_it(dut): pass\n")

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["ERROR: --dut-allow-in-use: *every time*"])
    assert farm.journal == []


def test_outside_its_hours(farm):
    # A window that ended an hour ago and starts again in an hour is never open now.
    hour = time.gmtime().tm_hour
    window = {"from": f"{(hour + 2) % 24}:00", "to": f"{(hour - 1) % 24}:00", "timezone": "UTC"}
    farm.device("tv", **FREE, windows=[window])

    farm.run(SAFE + "def test_it(dut): pass\n").assert_outcomes(skipped=1)

    assert "tv: outside its time windows" in farm.cases["it"].message


# 7. Failed or no result


def test_failed_and_no_result_differ(farm):
    farm.device("desk", script={"lose_connection": "x"})

    result = farm.run(
        """
def test_bad(dut): assert 1 == 2
def test_lost(dut): dut.lose_connection()
@pytest.fixture
def own(dut): raise OSError("my own mistake")
def test_own_fixture(own): pass
""",
        "--dut-repeat=0",
    )

    cases = farm.cases
    assert (cases["bad"].outcome, cases["bad"].tags) == ("failed", ["failure"])
    assert (cases["lost"].outcome, cases["lost"].tags) == ("no result", ["error"])
    assert cases["lost"].reason == "connection: the device stopped answering"
    assert "no result: connection: the device stopped answering" in cases["lost"].message
    assert (cases["own_fixture"].outcome, cases["own_fixture"].tags) == ("failed", ["error"])
    assert "no result" not in cases["own_fixture"].message
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(
        [
            "*= no result =*",
            "*test_lost: connection: the device stopped answering",
            "*1 failed*1 no result*",
        ]
    )
    # Every test cleaned up behind itself.
    assert steps(farm).count("release") == 3


def test_only_no_result_is_repeated(farm):
    farm.device("desk", script={"flaky": ["lost", "fine"]})

    result = farm.run(
        """
def test_flaky(dut): dut.flaky()
def test_bad(dut, record_property):
    record_property("mine", "1")
    assert 1 == 2
"""
    )

    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["*test_flaky: no result: connection: *; trying again (1 of 1)"])
    assert farm.cases["flaky"].outcome == "passed"
    assert farm.cases["flaky"].properties["repeated_after"].startswith("connection: ")
    assert steps(farm).count("flaky") == 2
    assert steps(farm).count("prepare") == 3


@pytest.mark.parametrize(("limit", "attempts"), [("0", 1), ("3", 4)])
def test_repeating_has_a_limit(farm, limit, attempts):
    farm.device("desk", script={"prepare": "busy"})

    farm.run("def test_it(dut): pass\n", f"--dut-repeat={limit}")

    assert steps(farm) == ["prepare", "release"] * attempts + ["close"]
    assert farm.cases["it"].reason == "busy: in use by another run until 12:30"


def test_negative_limit(farm):
    farm.device("desk")

    result = farm.run("def test_it(dut): pass\n", "--dut-repeat=-1")

    assert result.ret == pytest.ExitCode.USAGE_ERROR


def test_repeat_starts_with_fresh_fixtures(farm):
    farm.device("desk", script={"flaky": ["lost", "fine"]})

    farm.run(
        """
@pytest.fixture(scope="module")
def shared(): return []
@pytest.fixture
def fresh(): return []
def test_it(dut, fresh, shared, record_property):
    record_property("mine", "x")
    fresh.append(1)
    dut.flaky()
    assert fresh == [1]
"""
    ).assert_outcomes(passed=1)

    text = (farm.path / "junit.xml").read_text()
    assert text.count('name="mine"') == 1


def test_expected_failure_does_not_hide_no_result(farm):
    farm.device("desk")

    farm.run(
        """
@pytest.mark.xfail
def test_lost(dut): dut.lose_connection()
@pytest.mark.xfail(reason="known")
def test_known(dut): assert 0
@pytest.mark.xfail
def test_better(dut): pass
""",
        "--dut-repeat=0",
    )

    assert farm.cases["lost"].outcome == "no result"
    assert farm.cases["lost"].tags == ["error"]
    assert (farm.cases["known"].outcome, farm.cases["known"].reason) == (
        "failed",
        "expected: known",
    )
    assert farm.cases["better"].outcome == "passed"


def test_catching_everything_does_not_hide_no_result(farm):
    farm.device("desk")

    farm.run(
        """
def test_it(dut):
    try:
        dut.lose_connection()
    except Exception:
        pass
""",
        "--dut-repeat=0",
    )

    assert farm.cases["it"].outcome == "no result"


# Health


def test_unhealthy_device_is_set_aside(farm):
    farm.device("desk", script={"health": ["disk is full"]})

    result = farm.run("def test_one(dut): pass\ndef test_two(dut): pass\n")

    assert [case.outcome for case in farm.cases.values()] == ["no result"] * 2
    assert farm.cases["one"].reason == "unhealthy: desk: set aside: disk is full"
    assert steps(farm) == ["prepare", "health", "logs", "release", "close"]
    result.stdout.fnmatch_lines(["desk is set aside for the rest of this run: disk is full"])


def test_another_place_takes_over(farm):
    farm.device("desk", script={"health": ["disk is full"]})
    farm.device("spare")

    farm.run("def test_one(dut): pass\ndef test_two(dut): pass\n").assert_outcomes(passed=2)

    assert farm.cases["one"].properties["place"] == "spare"


def test_recovery(farm):
    farm.device("desk", script={"health": [["disk is full"], []]}, on_unhealthy="recover")

    farm.run("def test_one(dut): pass\n").assert_outcomes(passed=1)

    assert steps(farm)[:4] == ["prepare", "health", "recover", "health"]


@pytest.mark.parametrize(
    "script",
    [{"health": [["disk is full"], ["disk is full"]]}, {"health": ["full"], "recover": "error"}],
)
def test_recovery_that_does_not_help(farm, script):
    farm.device("desk", script=script, on_unhealthy="recover")

    farm.run("def test_one(dut): pass\ndef test_two(dut): pass\n")

    assert farm.cases["two"].reason.startswith("unhealthy: desk: set aside: ")
    assert steps(farm).count("recover") == 1


def test_warning_only(farm):
    farm.device("desk", script={"health": ["disk is full"]}, on_unhealthy="warn")

    result = farm.run("def test_one(dut): pass\n")

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["warning: desk is not healthy: disk is full"])


# After the test


@pytest.mark.parametrize("step", ["restore", "compare", "release"])
def test_failing_cleanup(farm, step):
    farm.device("desk", script={step: "error"})

    farm.run("def test_good(dut): pass\n")

    case = farm.cases["good"]
    assert (case.outcome, case.tags) == ("no result", ["error"])
    assert case.reason == f"not restored: desk: {step} failed: OSError: no route during {step}"
    assert steps(farm) == [*ROUND, "close"]  # the other steps still ran, once


def test_failing_cleanup_does_not_hide_a_failure(farm):
    farm.device("desk", script={"restore": "error"})

    result = farm.run("def test_bad(dut): assert 1 == 2\ndef test_next(dut): pass\n")

    text = (farm.path / "junit.xml").read_text()
    assert text.count("<failure") == 1
    assert "not restored" in text
    result.stdout.fnmatch_lines(["*1 failed*"])
    # The device is not used again.
    assert farm.cases["next"].outcome == "no result"
    assert steps(farm).count("prepare") == 1


def test_differences_are_reported(farm):
    farm.device("desk", script={"compare": [["settings", "timers"]]})

    farm.run("def test_good(dut): pass\n")

    expected = "not restored: desk: differs from before the test: settings, timers"
    assert farm.cases["good"].reason == expected


def test_missing_logs_do_not_spoil_the_result(farm):
    farm.device("desk", script={"logs": "error"})

    result = farm.run("def test_good(dut): pass\n")

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["warning: no logs from desk: no route during logs"])


@pytest.mark.parametrize("step", ["prepare", "versions", "snapshot"])
def test_error_before_the_test(farm, step):
    farm.device("desk", script={step: "error"})

    farm.run("def test_it(dut): print('TEST RUNS')\n", "--dut-repeat=0")

    assert farm.cases["it"].reason == f"error: desk: {step} failed: OSError: no route during {step}"
    done = steps(farm)
    assert "restore" not in done
    assert done[-2:] == ["release", "close"]


def test_own_fixture_cleans_up_before_the_device_does(farm):
    farm.device("desk")

    farm.run(
        """
@pytest.fixture
def skin(dut):
    yield
    dut.change()
def test_it(skin): pass
"""
    ).assert_outcomes(passed=1)

    assert steps(farm)[4:7] == ["change", "logs", "restore"]


# Interrupted


def test_interrupted_halfway(farm):
    farm.device("desk")

    result = farm.run(
        "def test_it(dut):\n    dut.change()\n    raise KeyboardInterrupt\n"
        "def test_next(dut): pass\n"
    )

    assert result.ret == pytest.ExitCode.INTERRUPTED
    done = "prepare health versions snapshot change logs restore compare release close"
    assert steps(farm) == done.split()
    case = farm.cases["it"]
    assert (case.outcome, case.tags) == ("no result", ["error"])
    assert case.reason == "interrupted: stopped before the test was done"
    assert case.properties["place"] == "desk"


@pytest.mark.parametrize("step", ["health", "logs", "restore", "compare", "release"])
def test_interrupted_during_a_step(farm, step):
    farm.device("desk", script={step: "interrupt"})

    result = farm.run("def test_it(dut): pass\ndef test_next(dut): pass\n")

    assert result.ret == pytest.ExitCode.INTERRUPTED
    done = steps(farm)
    assert done[-2:] == ["release", "close"]
    assert done.count("release") == 1
    assert farm.cases["it"].outcome == "no result"
    if step in ("logs", "restore"):
        assert done[-3] == "compare"


def test_failing_restore_after_an_interrupt(farm):
    farm.device("desk", script={"restore": "error"})

    result = farm.run("def test_it(dut):\n    raise KeyboardInterrupt\n")

    assert result.ret == pytest.ExitCode.INTERRUPTED
    assert "INTERNALERROR" not in result.stdout.str() + result.stderr.str()
    assert "restore failed" in farm.cases["it"].reason


@pytest.mark.skipif(sys.platform == "win32", reason="signals work differently")
def test_real_ctrl_c(farm):
    farm.device("desk")
    farm.pytester.makepyfile(
        "import time\ndef test_it(dut):\n    dut.change()\n    time.sleep(60)\n"
    )
    process = subprocess.Popen(
        [sys.executable, "-m", "pytest"], cwd=farm.path, stdout=subprocess.DEVNULL, env=os.environ
    )
    try:
        end = time.monotonic() + 30
        while "desk change" not in farm.journal and time.monotonic() < end:
            time.sleep(0.05)
        process.send_signal(signal.SIGINT)
        assert process.wait(30) == pytest.ExitCode.INTERRUPTED
    finally:
        process.kill()

    assert steps(farm)[-5:] == ["logs", "restore", "compare", "release", "close"]


def test_close_that_fails_turns_the_run_red(farm):
    farm.device("desk", script={"close": "error"})
    farm.device("unused", script={"close": "error"})

    result = farm.run("def test_it(dut): pass\n")

    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["error: closing desk failed: no route during close"])
    assert steps(farm, "unused") == []


def test_every_place_is_closed_when_the_first_one_fails(farm):
    for name in ("desk", "shelf"):
        farm.device(name, script={"close": "no result"}, properties={name: True})

    result = farm.run(
        """
@pytest.mark.dut("desk")
def test_desk(dut): pass
@pytest.mark.dut("shelf")
def test_shelf(dut): pass
"""
    )

    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(
        [
            f"error: closing {name} failed: connection: lost during close"
            for name in farm.devices_yaml
        ]
    )
    result.stdout.fnmatch_lines(["*= 2 passed*"])  # the end of a normal run


@pytest.mark.parametrize("options", [(), ("-q", "-q"), ("-s",)])
def test_a_place_can_tell_something_during_a_long_step(farm, monkeypatch, options):
    monkeypatch.delenv("PYTHONUNBUFFERED", raising=False)
    # Told right away, not when the step is done or when a buffer is full.
    farm.device("desk", script={"prepare": "tell", "health": "vanish"})

    result = farm.run("def test_it(dut): pass\n", *options)

    result.stdout.fnmatch_lines(["desk: prepare takes long"])


def test_what_a_place_tells_hides_secrets(farm):
    farm.setenv("DESK_PASSWORD", "prepare")
    password = {"password": {"secret": "DESK_PASSWORD"}}
    farm.device("desk", script={"prepare": "tell"}, settings=password)

    result = farm.run("def test_it(dut): pass\n")

    result.stdout.fnmatch_lines(["desk: *** takes long"])


# Mistakes in tests and files


def test_forbidden_action_that_was_not_announced(farm):
    farm.device("desk", forbidden=["mute"])

    farm.run("def test_it(dut): dut.mute()\n")

    assert farm.cases["it"].outcome == "failed"
    assert "desk forbids mute" in farm.cases["it"].message
    assert "mute" not in steps(farm)


def test_mistake_in_a_mark_stops_the_run(farm):
    farm.device("desk")

    result = farm.run("@pytest.mark.dut('two words')\ndef test_it(dut): pass\n")

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["ERROR: *::test_it: cannot read the need 'two words'*"])


def test_mark_without_the_fixture_warns(farm):
    result = farm.run(
        """
pytestmark = pytest.mark.dut("receiver")
def test_plain(): pass
@pytest.mark.dut("tuners>=2")
def test_it(): pass
"""
    )

    result.assert_outcomes(passed=2, warnings=1)
    result.stdout.fnmatch_lines(["*test_it has a `dut` mark but does not use the `dut` fixture*"])


def test_mistake_in_devices_yaml(farm):
    (farm.path / "devices.yaml").write_text("devices: {desk: {kind: pc, colour: red}}")

    result = farm.run("def test_it(dut): pass\n")

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["ERROR: devices.yaml: devices.desk.colour: unknown field*"])


def test_other_configuration_file(farm):
    farm.device("desk")
    (farm.path / "devices.yaml").rename(farm.path / "elsewhere.yaml")

    farm.run("def test_it(dut): pass\n", "--dut-config=elsewhere.yaml").assert_outcomes(passed=1)
    result = farm.run("def test_it(dut): pass\n", "--dut-config=nothing.yaml")
    assert result.ret == pytest.ExitCode.USAGE_ERROR


def test_fixture_asked_for_during_the_test(farm):
    farm.device("desk")

    farm.run("def test_it(request): request.getfixturevalue('dut').change()\n").assert_outcomes(
        passed=1
    )

    assert steps(farm)[-3:] == ["compare", "release", "close"]


def test_own_fixture_that_builds_on_ours(farm):
    farm.device("desk")

    farm.run(
        """
@pytest.fixture
def dut(dut):
    dut.lose_connection()
def test_it(dut): pass
"""
    )

    assert farm.cases["it"].outcome == "no result"
    assert steps(farm).count("prepare") == 2


# Nothing changes for others


def test_project_that_does_not_use_us(farm):
    # Our file name can also be somebody else's.
    (farm.path / "devices.yaml").write_text("- not ours\n")
    test = """
@pytest.fixture
def dut(): return "theirs"
def test_theirs(dut): assert dut == "theirs"
def test_bad(): assert 0
@pytest.mark.xfail
def test_known(): assert 0
"""

    farm.run(test).assert_outcomes(passed=1, failed=1, xfailed=1)
    with_us = (farm.path / "junit.xml").read_text()
    farm.run(test, "-p", "no:dvb_testfarm").assert_outcomes(passed=1, failed=1, xfailed=1)
    without_us = (farm.path / "junit.xml").read_text()

    def constant(text):
        return re.sub(r'(time|timestamp)="[^"]*"', "", text)

    assert constant(with_us) == constant(without_us)


# pytest-xdist


def test_xdist_is_refused_for_tests_with_a_device(farm):
    pytest.importorskip("xdist")
    farm.device("desk")

    result = farm.run("def test_it(dut): pass\ndef test_plain(): pass\n", "-n2")

    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines(["*does not work with pytest-xdist yet; run it without -n*"])
    assert farm.journal == []


# 6. Remarks: what somebody has to know although the test passed


def test_remarks_show_up_and_the_test_still_passes(farm):
    farm.device("desk", script={"remarks": ["new error in the log: KeyError", "a second one"]})

    result = farm.run("def test_it(dut): pass\n")

    result.assert_outcomes(passed=1)
    assert result.ret == 0
    result.stdout.fnmatch_lines(
        [
            "*device remarks*",
            "test_*.py::test_it: desk: new error in the log: KeyError",
            "test_*.py::test_it: desk: a second one",
        ]
    )
    assert farm.cases["it"].outcome == "passed"
    assert farm.cases["it"].properties["remarks"] == "new error in the log: KeyError; a second one"


def test_no_remarks_no_noise(farm):
    farm.device("desk")

    result = farm.run("def test_it(dut): pass\n")

    result.stdout.no_fnmatch_line("*device remarks*")
    assert "remarks" not in farm.cases["it"].properties


def test_remarks_of_an_attempt_that_is_repeated_are_kept(farm):
    farm.device("desk", script={"flaky": ["lost"], "remarks": ["the earlier round was cleaned up"]})

    farm.run("def test_it(dut): dut.flaky()\n")

    case = farm.cases["it"]
    assert case.outcome == "passed"
    assert case.properties["remarks"].startswith("the earlier round was cleaned up")


def test_remarks_that_cannot_be_made_do_not_spoil_the_result(farm):
    farm.device("desk", script={"remarks": "error"})

    result = farm.run("def test_it(dut): pass\n")

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["warning: no remarks from desk: no route during remarks"])


def test_remarks_hide_secrets(farm):
    farm.setenv("DEVICE_PASSWORD", "hunter2secret")
    farm.device(
        "desk",
        script={"remarks": ["login with hunter2secret refused"]},
        settings={"password": {"secret": "DEVICE_PASSWORD"}},
    )

    result = farm.run("def test_it(dut): pass\n")

    assert "hunter2secret" not in result.stdout.str()
    assert "hunter2secret" not in (farm.path / "junit.xml").read_text()
    result.stdout.fnmatch_lines(["*login with *** refused"])


# One message is enough


def test_a_fault_of_the_farm_is_told_once(farm):
    """The same long line for every test, and in every part of it, hides the rest."""
    farm.device("desk", script={"prepare": "error"})

    result = farm.run(
        """
@pytest.mark.parametrize("number", range(3))
def test_it(dut, number): pass
"""
    )

    text = result.stdout.str()
    assert text.count("no route during prepare") == 3  # right away, in the summary, and where
    name = "test_a_fault_of_the_farm_is_told_once.py::test_it"
    for number in (1, 2):
        assert f"\n{name}[{number}]: the same as {name}[0]\n" in text
    assert "repeated_after: the same" in text
    cases = farm.cases
    assert len(cases) == 3
    for case in cases.values():
        assert "no route during prepare" in case.properties["reason"]
        assert "no route during prepare" in case.properties["repeated_after"]
