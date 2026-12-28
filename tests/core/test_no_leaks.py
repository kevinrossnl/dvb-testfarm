# SPDX-License-Identifier: GPL-2.0-or-later
"""A secret in every place where pytest can print it: it never comes out."""

import json
import secrets

import pytest

TEST = """
import logging, os, sys, warnings

@pytest.fixture
def password(dut):
    return dut.device.settings["password"].reveal()

def test_assertion(password):
    everything = {"login": [password], "bytes": password.encode(), "long": "x" * 200 + password}
    copy = password
    assert password == "something else"

def test_exception(dut, password):
    settings = dict(os.environ)
    raise OSError(f"login with {password} refused")

def test_chain(password):
    try:
        int(password)
    except ValueError as error:
        raise RuntimeError(password) from error

def test_captured(password, record_property):
    print("stdout", password)
    print("stderr", password, file=sys.stderr)
    logging.getLogger("x").error("log %s", password)
    os.system("echo child $TV_PASSWORD")
    record_property("password", password)
    warnings.warn(f"warning {password}")
    assert 0

def test_passes(password, record_property):
    print("stdout", password)
    logging.getLogger("x").error("log %s", password)
    record_property("password", password)

def test_skips(password):
    pytest.skip(f"skip {password}")

def test_expected(password, request):
    request.applymarker(pytest.mark.xfail(reason=f"known {password}"))
    assert password == 1

def test_own_method(dut):
    dut.step("own")

@pytest.fixture
def broken_cleanup(password):
    yield
    raise OSError(password)

def test_cleanup(broken_cleanup): pass
"""


@pytest.mark.parametrize(
    "options",
    [
        (),
        ("--showlocals", "-vv", "-rA"),
        ("--tb=long", "--showlocals"),
        ("--tb=native",),
        ("--tb=short", "-rA", "--log-cli-level=DEBUG", "--log-file=log.txt"),
        ("-s", "--showlocals"),
        ("--capture=tee-sys", "--showlocals"),
        ("-o", "junit_logging=all", "-o", "junit_family=xunit1"),
    ],
    ids=" ".join,
)
def test_secret_is_nowhere(farm, options):
    # Made here, so that it is not in this file either.
    fake = secrets.token_urlsafe(12) + "'" + secrets.token_urlsafe(6)
    farm.setenv("TV_PASSWORD", fake)
    farm.device(
        "desk",
        script={"own": "leak", "logs": {"enigma2": f"password={fake}"}},
        settings={"password": {"secret": "TV_PASSWORD"}},
    )
    farm.device(
        "leaky",
        script={"prepare": "leak"},
        settings={"password": {"secret": "TV_PASSWORD"}},
        properties={"leaky": True},
    )
    test = TEST
    if {"-s", "--capture=tee-sys"} & set(
        options
    ):  # the output of a child process does not pass through Python
        test = test.replace('os.system("echo child $TV_PASSWORD")', "")
    test += '@pytest.mark.dut("leaky")\ndef test_place(dut): pass\n'

    result = farm.run(test, *options)

    assert result.parseoutcomes()["failed"] >= 5
    assert farm.cases["place"].outcome == "no result"
    output = {
        "stdout": result.stdout.str(),
        "stderr": result.stderr.str(),
        "junit": (farm.path / "junit.xml").read_text(),
    }
    if "--log-file=log.txt" in options:
        output["log"] = (farm.path / "log.txt").read_text()
    assert "***" in output["stdout"] and "***" in output["junit"]
    parts = [fake, *fake.split("'"), json.dumps(fake)[1:-1], fake[:6], fake[-6:]]
    for name, text in output.items():
        for part in parts:
            # Not in the message: that would show it after all.
            assert (part in text) is False, f"the secret is in {name}"


def test_secret_from_a_file(farm, tmp_path_factory):
    fake = secrets.token_hex(12)
    path = tmp_path_factory.mktemp("home") / "secrets"
    path.write_text(f"TV_PASSWORD={fake}\n")
    farm.device("desk", settings={"password": {"secret": "TV_PASSWORD"}})

    result = farm.run(
        "def test_it(dut): assert dut.device.settings['password'].reveal() == 'x'\n",
        f"--dut-secrets={path}",
    )

    result.assert_outcomes(failed=1)
    assert (fake in result.stdout.str()) is False
    result.stdout.fnmatch_lines(["*AssertionError: assert '[*][*][*]' == 'x'*"])


def test_place_without_its_secret_is_skipped(farm):
    farm.device("desk", settings={"password": {"secret": "TV_PASSWORD"}})

    farm.run("def test_it(dut): pass\n").assert_outcomes(skipped=1)

    assert "desk: the secret for settings.password has no value" in farm.cases["it"].message


def test_internal_error_is_cleaned(farm):
    fake = secrets.token_hex(12)
    farm.setenv("TV_PASSWORD", fake)
    farm.device("desk", settings={"password": {"secret": "TV_PASSWORD"}})
    farm.pytester.makeconftest(
        """
import os
def pytest_runtest_logreport(report):
    raise RuntimeError(os.environ["TV_PASSWORD"])
"""
    )

    result = farm.run("def test_it(dut): pass\n")

    output = result.stdout.str() + result.stderr.str()
    assert "INTERNALERROR" in output
    assert (fake in output) is False


def test_secret_after_ctrl_c_and_in_a_warning(farm):
    """Those reports and lines are made here, not by pytest."""
    fake = secrets.token_hex(12)
    farm.setenv("TV_PASSWORD", fake)
    farm.device(
        "desk",
        on_unhealthy="warn",
        script={"health": [f"no answer to {fake}"], "logs": {"enigma2": f"login {fake}\n"}},
        settings={"password": {"secret": "TV_PASSWORD"}},
    )
    test = (
        "def test_it(dut):\n"
        "    print('login', dut.device.settings['password'].reveal())\n"
        "    raise KeyboardInterrupt\n"
    )

    result = farm.run(test, "-o", "junit_logging=all")

    assert result.ret == pytest.ExitCode.INTERRUPTED
    result.stdout.fnmatch_lines(["warning: desk is not healthy: no answer to [*][*][*]"])
    text = result.stdout.str() + result.stderr.str() + (farm.path / "junit.xml").read_text()
    assert "login ***" in text
    assert (fake in text) is False
