# SPDX-License-Identifier: GPL-2.0-or-later
"""Commands go through ssh, and only to the receiver that is expected."""

import os
import shutil
import signal
import socket
import subprocess
import threading
import time

import pytest

from dvb_testfarm.connect.ssh import Ssh
from dvb_testfarm.outcome import NoResult, Reason

from .conftest import ADDRESS


def test_output_and_exit_code(ssh):
    answer = ssh.call("echo out; echo err >&2; exit 3")

    assert (answer.code, answer.stdout, answer.stderr) == (3, b"out\n", b"err\n")


def test_exit_code_255_is_an_answer(ssh):
    assert ssh.call("exit 255").code == 255


def test_binary_output(ssh):
    assert ssh.call(r"printf '\000\377\r\n'").stdout == b"\x00\xff\r\n"


def test_a_command_cannot_read_the_rest_of_the_script(ssh):
    assert ssh.call("cat\necho after").stdout == b"after\n"


def test_half_a_script_does_nothing(receiver, ssh, monkeypatch):
    make = ssh._wrap
    monkeypatch.setattr(ssh, "_wrap", lambda *arguments: make(*arguments)[:-40])

    with pytest.raises(NoResult):
        ssh.call("touch /tmp/written")

    assert not (receiver.root / "tmp/written").exists()


@pytest.mark.parametrize("line", ["", f"{ADDRESS} ssh-ed25519 OTHERKEY\n"], ids=["none", "other"])
def test_unknown_or_changed_host_key_is_refused(receiver, ssh, keys, line):
    known = keys / "known_hosts"
    known.write_text(line)

    with pytest.raises(NoResult) as caught:
        ssh.call("touch /tmp/written")

    assert caught.value.reason is Reason.CONNECTION
    assert "host key" in caught.value.detail
    assert not caught.value.repeat
    assert known.read_text() == line
    assert not (receiver.root / "tmp/written").exists()


def test_login_key_is_refused(ssh, keys):
    (keys / "login").write_text("ANOTHER")

    with pytest.raises(NoResult, match="refused the login key") as caught:
        ssh.call("true")

    assert not caught.value.repeat


@pytest.mark.parametrize(("fault", "started"), [("down", False), ("lost", True)])
def test_no_connection(receiver, ssh, fault, started):
    receiver.fault(fault)

    with pytest.raises(NoResult) as caught:
        ssh.call("true")

    assert caught.value.reason is Reason.CONNECTION
    assert caught.value.started is started
    assert ADDRESS not in str(caught.value)


def test_options_that_must_hold(receiver, ssh):
    ssh.call("true")

    (options,) = receiver.calls
    assert options["-F"] == "none"  # nothing from the settings of the user
    assert options["StrictHostKeyChecking"] == "yes"
    assert options["GlobalKnownHostsFile"] == "/dev/null"
    assert options["UpdateHostKeys"] == "no"
    assert options["PasswordAuthentication"] == "no"
    assert options["BatchMode"] == "yes"
    assert options["ForwardAgent"] == "no"
    assert options["ClearAllForwardings"] == "yes"
    assert options["IdentitiesOnly"] == "yes"  # not every key of the user, one by one
    assert options["IdentityAgent"] == "none"


@pytest.mark.parametrize("command", ["sleep 98", "sh -c 'sleep 98; true'", "sleep 98 & wait"])
def test_timeout_also_stops_the_command_on_the_receiver(receiver, ssh, command):
    with pytest.raises(TimeoutError, match="no answer within 1 s"):
        ssh.call(command, timeout=1)

    assert receiver.processes() == []


def test_ctrl_c_also_stops_the_command_on_the_receiver(receiver, ssh):
    threading.Timer(1, os.kill, (os.getpid(), signal.SIGINT)).start()

    with pytest.raises(KeyboardInterrupt):
        ssh.call("sleep 98")

    assert receiver.processes() == []


def test_ssh_is_not_installed(ssh, monkeypatch):
    monkeypatch.setenv("PATH", "")

    with pytest.raises(NoResult, match="ssh is not installed") as caught:
        ssh.call("true")

    assert caught.value.reason is Reason.ERROR


# The real programs


@pytest.fixture
def server(tmp_path):
    """The ssh server of OpenSSH on this computer, with keys of its own."""
    sshd = shutil.which("sshd", path=os.environ["PATH"] + ":/usr/sbin")
    if not sshd or not shutil.which("ssh"):
        pytest.skip("OpenSSH is not installed")
    for name in ("host", "login", "other"):
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", tmp_path / name], check=True
        )
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    (tmp_path / "config").write_text(
        f"ListenAddress 127.0.0.1:{port}\nHostKey {tmp_path / 'host'}\nStrictModes no\n"
        f"AuthorizedKeysFile {tmp_path / 'login.pub'}\nPidFile none\nUsePAM no\n"
    )
    if os.geteuid() == 0:
        os.makedirs("/run/sshd", exist_ok=True)
    process = subprocess.Popen(
        [sshd, "-D", "-e", "-f", tmp_path / "config"], stderr=subprocess.DEVNULL
    )
    for _ in range(100):
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.05)
    yield port
    process.terminate()
    process.wait()


def real(tmp_path, port, host_key="host", login="login"):
    kind, key, *_ = (tmp_path / f"{host_key}.pub").read_text().split()
    folder = tmp_path / "with space"
    folder.mkdir()
    (folder / "known").write_text(f"[127.0.0.1]:{port} {kind} {key}\n")
    user = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    return Ssh("real", "127.0.0.1", tmp_path / login, folder / "known", user=user, port=port)


def test_real_ssh(server, tmp_path):
    answer = real(tmp_path, server).call("echo hello; exit 4")

    assert (answer.code, answer.stdout, answer.stderr) == (4, b"hello\n", b"")


def test_real_ssh_refuses_another_host_key(server, tmp_path):
    connection = real(tmp_path, server, host_key="other")
    before = connection.known_hosts.read_text()

    with pytest.raises(NoResult, match="host key"):
        connection.call(f"touch {tmp_path / 'written'}")

    assert connection.known_hosts.read_text() == before
    assert not (tmp_path / "written").exists()


def test_real_ssh_refuses_an_unknown_host(server, tmp_path):
    connection = real(tmp_path, server)
    connection.known_hosts.write_text("")

    with pytest.raises(NoResult, match="host key"):
        connection.call("true")

    assert connection.known_hosts.read_text() == ""


def test_real_ssh_with_another_login_key(server, tmp_path):
    with pytest.raises(NoResult, match="refused the login key"):
        real(tmp_path, server, login="other").call("true")


def test_real_ssh_without_a_server(tmp_path, server):
    connection = real(tmp_path, server)
    connection.port = 1

    with pytest.raises(NoResult, match="does not answer") as caught:
        connection.call("true")

    assert caught.value.started is False
