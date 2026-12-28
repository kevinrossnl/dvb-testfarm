# SPDX-License-Identifier: GPL-2.0-or-later
"""A backup before the first test, without any secret in it."""

import io
import stat
import tarfile

import pytest

from dvb_testfarm import backup as module
from dvb_testfarm.backup import SecretFound, make, refuse_secrets
from dvb_testfarm.secrets import Hidden
from dvb_testfarm.systems.enigma2 import Enigma2

from .conftest import SETTINGS


def content(path):
    with tarfile.open(path) as archive:
        return {member.name: archive.extractfile(member).read().decode() for member in archive}


def test_what_is_in_it(receiver, ssh, tmp_path):
    before = receiver.everything()

    path = make(ssh, Enigma2(), tmp_path / "backups")

    files = content(path)
    assert files["etc/enigma2/lamedb"] == "eDVB services /4/\nservices\n"
    assert "etc/enigma2/userbouquet.favourites.tv" in files
    assert "etc/tuxbox/satellites.xml" in files
    assert "config.usage.setup_level=expert\n" in files["etc/enigma2/settings"]
    assert receiver.everything() == before


def test_no_secret_is_in_it_and_its_name_is_listed(receiver, ssh, tmp_path):
    receiver.file("etc/enigma2/plugin.conf", 'user = "somebody"\npassword = "hunter2conf"\n')
    receiver.file("etc/enigma2/portal.json", '{"user": "me", "pass": "hunter2json"}\n')
    receiver.file("etc/enigma2/name with $(odd) 'signs'.tv", "fine")

    path = make(ssh, Enigma2(), tmp_path)

    files = content(path)
    assert not any("hunter2" in text or "somebody" in text for text in files.values())
    assert "4711" not in files["etc/enigma2/settings"]
    left_out = files["LEFT-OUT.txt"].splitlines()
    assert set(left_out) == {
        "/etc/enigma2/example/account.token",
        "/etc/enigma2/plugin.conf",
        "/etc/enigma2/portal.json",
        "/etc/enigma2/userbouquet.stream.tv",
        "/etc/enigma2/settings: config.ParentalControl.setuppin",
        "/etc/enigma2/settings: config.plugins.example.password",
        "/etc/enigma2/settings: config.plugins.example.url",
    }
    assert files["etc/enigma2/name with $(odd) 'signs'.tv"] == "fine"


def test_only_the_user_can_read_it(ssh, tmp_path):
    path = make(ssh, Enigma2(), tmp_path / "backups")

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_a_secret_that_slips_through_is_not_stored(receiver, ssh, tmp_path, monkeypatch):
    """As if the choice on the receiver has a hole."""
    monkeypatch.setattr(module, "LIST", module.LIST.replace("^/secret /", "^/file /"))

    with pytest.raises(SecretFound) as caught:
        make(ssh, Enigma2(), tmp_path)

    assert "/etc/enigma2/example/account.token" in str(caught.value)
    assert "hunter2" not in str(caught.value)
    assert list(tmp_path.glob("*.tar.gz*")) == []


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("etc/enigma2/settings", SETTINGS),
        ("etc/enigma2/settings", "config.example.account=" + "a1" * 20),
        ("etc/enigma2/settings", "config.example.value=" + "a1" * 20),
        ("etc/enigma2/x.conf", "api_key: abcdef"),
        ("etc/enigma2/x.xml", '<login token="abc"/>'),
        ("etc/enigma2/x.txt", "see http://me:hunter2@example.com/"),
        ("etc/enigma2/x.json", '{"user": "me", "pass": "hunter2"}'),
        ("etc/enigma2/x", "-----BEGIN RSA PRIVATE KEY-----"),
        ("etc/enigma2/x.token", "x"),
    ],
)
def test_the_check_on_this_computer(name, text):
    with pytest.raises(SecretFound):
        refuse_secrets({name: text.encode()}, Enigma2.settings_file)


def test_the_check_knows_the_secrets_of_the_user(monkeypatch):
    class Hidden:
        def holds(self, text):
            return "swordfish" in text

    monkeypatch.setattr(module, "HIDDEN", Hidden())

    with pytest.raises(SecretFound):
        refuse_secrets({"etc/enigma2/notes": b"swordfish"}, Enigma2.settings_file)


def test_a_test_pin_does_not_stop_the_backup(monkeypatch):
    hidden = Hidden()
    hidden.add_pin("4711")
    monkeypatch.setattr(module, "HIDDEN", hidden)
    refuse_secrets({"etc/enigma2/lamedb": b"4711:00c00000:0001"}, Enigma2.settings_file)


def test_old_backups_go_and_files_of_the_user_stay(ssh, tmp_path, monkeypatch):
    monkeypatch.setattr(module, "KEEP", 2)
    for number in range(3):
        (tmp_path / f"2020010{number + 1}-000000.tar.gz").touch()
    (tmp_path / "mine.tar.gz").touch()

    path = make(ssh, Enigma2(), tmp_path)

    names = {file.name for file in tmp_path.glob("*.tar.gz")}
    assert names == {"20200103-000000.tar.gz", "mine.tar.gz", path.name}


def test_big_files_are_left_out(receiver, ssh, tmp_path):
    receiver.file("etc/enigma2/epg.dat", "x" * (module.LARGEST_KB * 1024 + 1))

    files = content(make(ssh, Enigma2(), tmp_path))

    assert "etc/enigma2/epg.dat" not in files
    assert "/etc/enigma2/epg.dat" in files["LEFT-OUT.txt"].splitlines()


def test_io_is_real_tar(ssh, tmp_path):
    data = make(ssh, Enigma2(), tmp_path).read_bytes()
    assert tarfile.open(fileobj=io.BytesIO(data)).getnames()


def test_many_files_do_not_take_long(receiver, ssh, tmp_path):
    for number in range(300):
        receiver.file(f"etc/enigma2/userbouquet.{number}.tv", f"{number}")
    receiver.program("grep", f'echo >>"{receiver.home}/greps"; exec /usr/bin/grep "$@"')

    assert "etc/enigma2/userbouquet.299.tv" in content(make(ssh, Enigma2(), tmp_path))

    assert len((receiver.home / "greps").read_text()) < 10


def test_no_backup_when_the_receiver_cannot_search(receiver, ssh, tmp_path):
    """Then the files with a secret are unknown, so nothing may come over."""
    receiver.program("grep", 'case "$1" in -r*) exit 2 ;; esac; exec /usr/bin/grep "$@"')

    with pytest.raises(RuntimeError, match="code 3"):
        make(ssh, Enigma2(), tmp_path / "backups")
