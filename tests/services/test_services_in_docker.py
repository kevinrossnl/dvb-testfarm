# SPDX-License-Identifier: GPL-2.0-or-later
"""The real services, in Docker. Skipped without it, and in CI."""

import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

from dvb_testfarm.services import KINDS, Services, media
from dvb_testfarm.services.packages import Package, feed
from dvb_testfarm.wait import wait_until

ROOT = Path(__file__).resolve().parents[2]


def docker_works():
    if "CI" in os.environ or not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "version"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not docker_works(), reason="needs Docker, and not in CI")

NAME = os.environ.get("DVB_TESTFARM_SERVICES_NAME", "dvb-testfarm-services")
FILES = {"stream": None, "satip": None, "packages": feed(Package("example", "1.0", {}))}


def containers():
    names = ["docker", "ps", "--all", "--format={{.Names}}", f"--filter=name={NAME}-"]
    return set(subprocess.run(names, capture_output=True, text=True, check=True).stdout.split())


@pytest.fixture
def farm():
    before = containers()
    farm = Services(NAME)
    yield farm
    farm.stop()
    assert containers() <= before


def answers(service):
    """Tell how the service reacts to a new client: answer, refused or silent."""
    if service.name in ("smb", "nfs"):
        return read_share(service, "test.srt")[0]
    try:
        with socket.create_connection((service.host, service.port), 2) as connection:
            connection.settimeout(2)
            question = "OPTIONS / RTSP/1.0" if service.name == "satip" else "GET / HTTP/1.0"
            connection.sendall(f"{question}\r\n\r\n".encode())
            return "answer" if connection.recv(10) else "refused"
    except TimeoutError:
        return "silent"
    except ConnectionError:
        return "refused"


def read_share(service, name):
    """Get a file with a client that needs no mount, from inside the container."""
    if service.name == "smb":
        command = ["smbclient", "//127.0.0.1/media", "-N", "-t", "2", "-c", f"get {name} /tmp/got"]
        # -t is for one answer; the connection itself has a limit of its own.
        command = ["timeout", "4", *command]
    else:
        url = f"nfs://127.0.0.1/media/{name}?version=4&nfsport=2049"
        command = ["timeout", "4", "nfs-cp", url, "/tmp/got"]
    service.container.execute(["rm", "-f", "/tmp/got"])
    done = service.container.execute(command, 20)
    if done.returncode == 0:
        return "answer", service.container.execute(["cat", "/tmp/got"]).stdout
    return ("silent" if done.returncode == 124 else "refused"), done.stdout + done.stderr


# https needs beside=dut, a device in a container; it has its own test in test_https.py.
@pytest.mark.parametrize("name", [name for name in KINDS if name != "https"])
def test_starts_goes_away_comes_back_and_stops(farm, name):
    files = {"test.srt": media("test.srt")} if name in ("smb", "nfs") else FILES[name]

    service = farm.start(name, files=files)

    assert answers(service) == "answer"
    for how in ("refused", "silent", "refused"):
        with service.away(how):
            assert answers(service) == how
        wait_until(lambda: answers(service) == "answer", 10, f"{name} after {how}")
    assert containers()
    farm.stop()
    assert not {found for found in containers() if found == service.container.name}


@pytest.mark.parametrize("name", ["smb", "nfs"])
def test_storage_reads_and_writes(farm, name):
    share = farm.start(name)

    assert read_share(share, "test.ts") == ("answer", media("test.ts").read_bytes())

    if name == "smb":
        command = ["smbclient", "//127.0.0.1/media", "-N", "-c", "put /etc/hostname new"]
    else:
        command = ["nfs-cp", "/etc/hostname", "nfs://127.0.0.1/media/new?version=4&nfsport=2049"]
    assert share.container.execute(command).returncode == 0
    assert read_share(share, "new")[1] == share.container.execute(["hostname"]).stdout
    share.vanish()
    share.come_back()
    # What was written survives with smb; nfs starts again with its own files.
    assert read_share(share, "new")[0] == ("answer" if name == "smb" else "refused")
    assert read_share(share, "test.ts")[0] == "answer"


def test_stream_that_goes_away_halfway(farm):
    stream = farm.start("stream")
    with urllib.request.urlopen(f"{stream.url}/live/test.ts", timeout=5) as live:
        assert live.read(188 * 100)[0] == 0x47
        stream.vanish("silent")
        with pytest.raises(TimeoutError):
            while live.read(65536):
                pass
        stream.come_back()
    with urllib.request.urlopen(f"{stream.url}/live/test.ts", timeout=5) as live:
        assert live.read(188)
        stream.vanish()
        # Closed: the end of the stream, or an error, but not a wait.
        try:
            while live.read(65536):
                pass
        except ConnectionError:
            pass


@pytest.mark.skipif(not shutil.which("dpkg-deb"), reason="needs dpkg-deb, to read a package")
def test_package_can_be_read(tmp_path):
    package = Package("example", "1.0", {"/usr/lib/x/a.py": b"print()"}, depends="python3")
    path = tmp_path / package.file
    path.write_bytes(package.data)

    def ask(option):
        return subprocess.run(["dpkg-deb", option, path], capture_output=True, text=True).stdout

    assert "Depends: python3" in ask("--info")
    assert "./usr/lib/x/a.py" in ask("--contents")


def test_only_this_computer_can_reach_it(farm):
    stream = farm.start("stream")

    command = ["docker", "port", stream.container.name]
    ports = subprocess.run(command, capture_output=True, text=True).stdout.split()

    assert ports == ["8000/tcp", "->", f"127.0.0.1:{stream.port}"]


@pytest.mark.parametrize("how", [signal.SIGINT, signal.SIGKILL])
def test_stopped_halfway(pytester, how):
    """No container stays behind, neither after Ctrl-C nor when pytest is killed."""
    pytester.makepyfile(
        """
import pathlib, time

def test_it(services):
    services.start("stream")
    pathlib.Path("started").touch()
    time.sleep(120)
"""
    )
    before = containers()
    # A program that was started in the background ignores SIGINT, and passes that on.
    program = (
        "import signal, sys, pytest;"
        " signal.signal(signal.SIGINT, signal.default_int_handler);"
        " sys.exit(pytest.main(sys.argv[1:]))"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", program, f"--services-name={NAME}"],
        cwd=pytester.path,
        stdout=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        wait_until((pytester.path / "started").exists, 90, "the test to start")
        assert containers() - before
        if how == signal.SIGINT:
            os.killpg(process.pid, how)
            assert process.wait(60) == pytest.ExitCode.INTERRUPTED
        else:
            process.kill()
            wait_until(lambda: containers() <= before, 30, "the container to go away")
        assert containers() <= before
    finally:
        process.kill()


def test_replay_of_t17(tmp_path):
    devices = tmp_path / "devices.yaml"
    devices.write_text(
        f"devices: {{client: {{kind: satip-client, settings: {{name: {NAME}-client}}}}}}"
    )
    result = subprocess.run(
        [sys.executable, "-m", "dvb_testfarm.replay", "satip-client.commit=f54c2d0"]
        + ["replays/t17_satip_tune_timeout.py", f"--dut-config={devices}"]
        + [f"--services-name={NAME}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout
    faults = (
        "first_channel next_channel_after_the_time_of_the_first no_signal server_that_went_away"
    )
    for name in faults.split():
        line = rf"::test_{name} +failed at ecfb1b7\w+ +passed at f54c2d080841"
        assert re.search(line, result.stdout), name
    assert "timed out after 0" in result.stdout
