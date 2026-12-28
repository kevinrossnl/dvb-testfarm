# SPDX-License-Identifier: GPL-2.0-or-later
"""How a test starts, loses and gets back a service."""

import json
from types import SimpleNamespace

import pytest

from dvb_testfarm.outcome import NoResult
from dvb_testfarm.services import Services, media
from dvb_testfarm.wait import wait_until


@pytest.fixture
def farm(docker):
    farm = Services("example")
    yield farm
    farm.stop()


def test_start_and_stop(farm, docker):
    service = farm.start("stream", files={"a/b.ts": b"content"}, port="any")

    assert service.url == "http://127.0.0.1:49152"
    (container,) = docker.containers
    assert (container / "files/a/b.ts").read_bytes() == b"content"
    assert json.loads((container / "options.json").read_text()) == {"port": "any"}
    farm.stop()
    assert docker.containers == []


def test_own_test_file_by_default(farm, docker):
    farm.start("satip")

    found = docker.containers[0] / "files/test.ts"
    assert found.read_bytes() == media("test.ts").read_bytes()


def test_reached_from_this_computer_only(farm, docker):
    farm.start("smb")

    (create,) = docker.calls("create")
    assert "--publish=127.0.0.1::445 " in create
    assert "--cap-drop=ALL" in create and "privileged " not in create.replace("no-new-", "")


def test_beside_a_device_in_a_container(farm, docker):
    service = farm.start("satip", beside=SimpleNamespace(container="the-device"))

    (create,) = docker.calls("create")
    assert "--network=container:the-device" in create and "--publish" not in create
    assert service.url == "rtsp://127.0.0.1:554"


def test_receiver_needs_an_address(farm, docker):
    receiver = SimpleNamespace(receiver=True)
    with pytest.raises(pytest.skip.Exception, match="--services-address"):
        farm.start("smb", beside=receiver)
    assert docker.journal == []

    farm.address = "192.0.2.1"
    assert farm.start("smb", beside=receiver).host == "192.0.2.1"
    assert "--publish=192.0.2.1::445" in docker.calls("create")[0]


@pytest.mark.parametrize("how, words", [("refused", "down up"), ("silent", "freeze thaw")])
def test_going_away_and_coming_back(farm, docker, how, words):
    away, back = words.split()
    service = farm.start("stream")
    docker.answer(**{away: "failed: this one", back: "failed: that one"})

    with pytest.raises(NoResult, match="stream: failed: this one"):
        service.vanish(how)
    docker.answer()
    with service.away(how):
        assert service.away_as == how
        with pytest.raises(ValueError, match="away already"):
            service.vanish()
    with pytest.raises(ValueError, match="not away"):
        service.come_back()


def test_mistakes(farm, docker):
    service = farm.start("stream")
    for mistake, message in (
        (lambda: farm.start("ftp"), "there is no service ftp; known: https, nfs, packages"),
        (lambda: farm.start("packages"), "needs files"),
        (lambda: farm.start("smb", files={"../x": b""}), "not a name for a file"),
        (lambda: service.vanish("slowly"), "refused, silent"),
    ):
        with pytest.raises(ValueError, match=message):
            mistake()


def test_service_that_does_not_start(farm, docker):
    docker.answer(up="failed: the service ended with code 1: no files")

    with pytest.raises(NoResult, match="ended with code 1: no files"):
        farm.start("stream")
    farm.stop()
    assert docker.containers == []


def test_container_that_stops(farm, docker):
    docker.answer(freeze="stopped")
    service = farm.start("stream")

    with pytest.raises(NoResult):
        service.vanish("silent")
        service.come_back()
    # On a busy computer the end comes later than the error. The fixture would
    # then ask a container that is just going away, and give no result as well.
    wait_until(lambda: not service.container.alive, 30, "the end of the container")


def test_everything_is_removed_when_one_ended_by_itself(docker):
    farm = Services("example")
    farm.start("stream")
    farm.start("satip")
    docker.answer(check="failed: the service ended with code 3")

    with pytest.raises(NoResult, match="satip: failed: the service ended with code 3"):
        farm.stop()
    assert docker.containers == []


def test_the_fixture(pytester, docker):
    pytester.makepyfile(
        """
def test_fails(services):
    services.start("stream")
    assert services.running == []

def test_skips(services):
    class Receiver: receiver = True
    services.start("stream", beside=Receiver)

def test_without_result(services):
    services.start("stream").vanish()
"""
    )
    docker.answer(down="failed: stuck")

    result = pytester.runpytest_subprocess("--services-name=mine")

    result.stdout.fnmatch_lines(["*test_without_result: error: *stream: failed: stuck"])
    result.stdout.fnmatch_lines(["*1 failed, 1 skipped, 1 no result*"])
    assert docker.containers == []
    assert all("--name=mine-stream-" in line for line in docker.calls("create"))


def test_receiver_tests_are_skipped_without_a_receiver(pytester):
    from pathlib import Path

    path = Path(__file__).with_name("on_receiver.py")
    (pytester.path / "devices.yaml").write_text("devices: {desk: {kind: pc}}")

    result = pytester.runpytest_subprocess(
        path, f"--rootdir={pytester.path}", "--dut-impact=reversible", "-rs"
    )

    result.assert_outcomes(skipped=5)
    result.stdout.fnmatch_lines(["*does not offer receiver, wifi.test_network*"])
