# SPDX-License-Identifier: GPL-2.0-or-later
"""The real VDR, in Docker. Skipped without it, and in CI."""

import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from dvb_testfarm.config import parse_config
from dvb_testfarm.needs import Needs
from dvb_testfarm.places.base import build_places, load_kinds
from dvb_testfarm.secrets import SecretStore
from dvb_testfarm.services.vdr import by_country
from dvb_testfarm.systems import ProgramError
from dvb_testfarm.wait import wait_until

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples/vdr"
NAME = os.environ.get("DVB_TESTFARM_VDR_NAME", "dvb-testfarm-vdr")
CONF = "/var/lib/vdr/channels.conf"
ONE = "114 MHz;Example:114000:M64:C:6875:0:0:0:0:1:0:0:0"


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")


def containers():
    command = ["docker", "ps", "--all", "--format={{.Names}}", f"--filter=name={NAME}-"]
    return set(subprocess.run(command, capture_output=True, text=True, check=True).stdout.split())


@pytest.fixture
def dut():
    config = parse_config({"devices": {"tv": {"kind": "vdr", "settings": {"name": NAME}}}})
    (place,) = build_places(config, load_kinds(config), SecretStore({}))
    place.prepare(Needs(), "a test")
    name = place.container
    assert name in containers()
    yield place
    place.release()
    place.close()
    assert name not in containers()


def test_it_starts_without_channels(dut):
    assert dut.health() == []
    assert dut.versions()["version"].startswith("2.")
    assert dut.channels() == []
    assert "VDR version" in dut.logs()["vdr"]


def test_the_lists_of_a_country_twice(dut):
    for lists in by_country(EXAMPLE / "lists").values():
        first = dut.load(*lists)
        assert first.channels and not first.refused and not first.changed
        assert dut.load(*lists) == first
        on_disk = dut.read(CONF)
        dut.restart()
        assert dut.channels() == first.channels
        assert dut.read(CONF) == on_disk


def test_a_list_takes_the_place_of_the_one_before(dut):
    dut.load(ONE.encode())
    other = ONE.replace("114", "122")
    assert dut.load(other.encode()).channels == [other]


def test_a_channel_that_is_there_twice(dut):
    double = ONE.replace("114 MHz", "again")
    loaded = dut.load(f":Zigö\n{ONE}\n".encode(), double.encode())

    assert loaded.channels == [ONE]
    assert loaded.left_out == [double]
    assert loaded.refused == loaded.changed == []


def test_one_wrong_line_and_vdr_has_no_channels(dut):
    """It goes on and says nothing, except in its log."""
    other = ONE.replace("114", "122")
    loaded = dut.load(f"{ONE}\nnonsense\n{other}\n".encode())

    assert loaded.refused == ["line 2: nonsense"]
    assert loaded.channels == []
    assert loaded.left_out == [ONE, other]


def test_names_with_other_letters(dut):
    line = ONE.replace("Example", "Zigö Österreich")
    assert dut.load(line.encode()).channels == [line]


def test_ask(dut):
    dut.load(ONE.encode())
    assert dut.svdrp("LSTC 1") == [f"1 {ONE}"]
    with pytest.raises(ProgramError, match='500 .*"FOO"'):
        dut.svdrp("FOO")
    dut.stop_program()
    with pytest.raises(ProgramError, match="does not answer"):
        dut.svdrp("LSTC")
    dut.stop_program()  # harmless
    dut.start_program()
    assert dut.channels() == [ONE]


def test_vdr_that_cannot_start(dut):
    """Without the plugin it has no tuner, and then it ends."""
    dut.stop_program()
    dut.write("/usr/lib/vdr/plugins/libvdr-satip.so.2.6.9", b"no plugin")
    with pytest.raises(ProgramError, match="did not start"):
        dut.start_program()


def pytest_command(*options):
    # A program that was started in the background ignores SIGINT, and passes that on.
    program = (
        "import signal, sys, pytest;"
        " signal.signal(signal.SIGINT, signal.default_int_handler);"
        " sys.exit(pytest.main(sys.argv[1:]))"
    )
    return [sys.executable, "-c", program, *options, "-p", "no:cacheprovider"]


def test_the_example():
    done = subprocess.run(
        pytest_command(f"--rootdir={EXAMPLE}", "--dut-impact=reversible"),
        cwd=EXAMPLE,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout
    assert "2 passed" in done.stdout and "skipped" not in done.stdout


@pytest.mark.parametrize("how", ["by itself", signal.SIGINT, signal.SIGKILL])
def test_nothing_stays_behind(tmp_path, how):
    """The test of a user ends, or is stopped with Ctrl-C, or pytest is killed."""
    (tmp_path / "devices.yaml").write_text(
        f"devices: {{tv: {{kind: vdr, settings: {{name: {NAME}}}}}}}"
    )
    (tmp_path / "test_it.py").write_text(
        "import pathlib, time, pytest\n"
        '@pytest.mark.dut("system=vdr", impact="safe")\n'
        "def test_it(dut):\n"
        '    here = pathlib.Path(__file__).with_name("new")\n'
        "    here.write_text(dut.container)\n"
        '    here.rename(here.with_name("started"))\n'
        f"    time.sleep({3 if how == 'by itself' else 120})\n"
    )
    process = subprocess.Popen(
        pytest_command(f"--rootdir={tmp_path}"),
        cwd=tmp_path,
        stdout=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        wait_until((tmp_path / "started").exists, 90, "the test to start")
        name = (tmp_path / "started").read_text()
        assert name in containers()
        if how == signal.SIGKILL:
            process.kill()
            wait_until(lambda: name not in containers(), 30, "the container to go away")
            return
        if how == signal.SIGINT:
            os.killpg(process.pid, how)
        assert process.wait(60) == (0 if how == "by itself" else pytest.ExitCode.INTERRUPTED)
        assert name not in containers()
    finally:
        process.kill()
        process.wait()
