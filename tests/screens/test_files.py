# SPDX-License-Identifier: GPL-2.0-or-later
"""Files are broken in the way a test asks, and afterwards everything is as before."""

import os

import pytest

from dvb_testfarm.outcome import NoResult
from dvb_testfarm.screens.files import KEPT, Files

pytestmark = pytest.mark.skipif(os.name == "nt", reason="needs a POSIX shell")


def picture_of(folder):
    """Return everything below a folder: content, rights, time and number on the disk."""
    found = {}
    for path in sorted(folder.rglob("*")):
        state = path.lstat()
        content = path.read_bytes() if path.is_file() and not path.is_symlink() else None
        found[os.fsencode(path)] = (content, state.st_mode, state.st_ino)
        if content is not None:
            found[os.fsencode(path)] += (state.st_mtime_ns,)
    return found


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "etc"
    folder.mkdir()
    (folder / "lamedb").write_bytes(b"0123456789" * 10)
    (folder / "lamedb").chmod(0o640)
    (folder / "settings").write_text("config.a=1\nconfig.ab=2\nconfig.password=hidden\n")
    (folder / "link").symlink_to("lamedb")
    (folder / "movie").mkdir()
    (folder / "movie" / "one.ts").write_bytes(b"a film")
    return folder


@pytest.fixture
def files(fake_screens):
    return Files(fake_screens.dut)


def test_everything_is_put_back(files, folder):
    before = picture_of(folder)

    files.cut(f"{folder}/lamedb", keep=15)
    files.cut(f"{folder}/lamedb", keep=5)  # always of the real one
    assert (folder / "lamedb").read_bytes() == b"01234"
    assert (folder / "lamedb").stat().st_mode & 0o777 == 0o640
    files.remove(f"{folder}/movie")
    assert not (folder / "movie").exists()
    files.put(f"{folder}/link", b"no link")
    files.put(f"{folder}/new/deep/file", b"new")
    files.put(f"{folder}/new/other", b"new")
    files.settings(f"{folder}/settings", {"config.a": "it's 3", "config.b": 4})
    assert (folder / "settings").read_text() == (
        "config.ab=2\nconfig.password=hidden\nconfig.a=it's 3\nconfig.b=4\n"
    )
    files.put_back()

    assert picture_of(folder) == before


def test_damage(files, folder):
    files.damage(f"{folder}/lamedb")

    data = (folder / "lamedb").read_bytes()
    assert len(data) == 100 and data[:50] == b"0123456789" * 5
    with pytest.raises(UnicodeDecodeError):
        data.decode()


def test_a_name_that_is_not_utf8(files, folder):
    before = picture_of(folder)
    path = os.fsencode(folder) + b"/movie/caf\xe9 'x'.ts"

    files.put(f"{folder}/movie/one.ts", b"a name that is text, in the same folder")
    files.put(path, b"data")
    assert open(path, "rb").read() == b"data"
    files.put_back()

    assert picture_of(folder) == before


def test_settings_again_keep_what_was_saved_since(files, folder):
    path = folder / "settings"
    before = path.read_text()
    path.chmod(0o600)
    files.settings(str(path), {"config.a": 3})
    path.write_text(path.read_text() + "config.saved=by enigma2\n")

    files.settings(str(path), {"config.b": "{4}"})

    assert path.read_text() == (
        "config.ab=2\nconfig.password=hidden\nconfig.a=3\nconfig.saved=by enigma2\nconfig.b={4}\n"
    )
    assert path.stat().st_mode & 0o777 == 0o600
    files.put_back()
    assert path.read_text() == before


def test_a_settings_file_that_is_not_there(files, folder):
    files.settings(f"{folder}/none", {"a": 1})
    assert (folder / "none").read_text() == "a=1\n"

    files.put_back()
    assert not (folder / "none").exists()


def test_what_is_not_there_cannot_be_broken(files, folder):
    for change in (files.remove, files.damage, lambda path: files.cut(path, 1)):
        with pytest.raises(FileNotFoundError):
            change(f"{folder}/none")


@pytest.mark.parametrize("path", ["etc/x", "/", "/etc", "/etc/../x/y", "/etc/a\nb"])
def test_paths_that_are_refused(files, path):
    with pytest.raises(ValueError, match="not a path"):
        files.put(path, b"")


def test_the_leftovers_of_an_earlier_test_are_not_overwritten(files, folder):
    files.cut(f"{folder}/lamedb", keep=1)  # and then the power goes off

    with pytest.raises(NoResult, match="an earlier test left files"):
        Files(files.dut).cut(f"{folder}/lamedb", keep=2)

    assert (folder / KEPT / "lamedb").read_bytes() == b"0123456789" * 10


def test_a_file_that_does_not_come_back_is_told(files, folder):
    files.cut(f"{folder}/lamedb", keep=1)
    (folder / KEPT / "lamedb").unlink()

    with pytest.raises(NoResult, match="not as before the test: .*lamedb"):
        files.put_back()

    assert (folder / "lamedb").exists()  # better a broken one than none


def test_put_back_after_a_test_that_fails(project, folder):
    before = picture_of(folder)

    result = project.run(
        f"""
def test_it(files):
    files.remove("{folder}/lamedb")
    assert False
"""
    )

    result.assert_outcomes(failed=1)
    assert picture_of(folder) == before


def test_enigma2_is_off_while_files_are_put_back(project, folder):
    """Otherwise it can write its old settings over them. A receiver starts again."""
    result = project.run(
        f"""
import dvb_testfarm.screens.files as module

pytestmark = pytest.mark.dut(impact="reversible")
seen = []

@pytest.fixture(autouse=True)
def spy(dut, monkeypatch):
    real = module.Files.put_back
    def put_back(self):
        if self.changed:
            seen.append(dut.session.in_exec)
        real(self)
    monkeypatch.setattr(module.Files, "put_back", put_back)
    yield
    seen.append(dut.session.in_exec)

def test_it(screens, files):
    with screens.stopped():
        files.cut("{folder}/lamedb", keep=1)
    assert screens.current()

def test_order(): assert seen == [False, True]
""",
        kind="tv",
    )

    result.assert_outcomes(passed=2)


@pytest.mark.parametrize("mark", ["", "@pytest.mark.dut(impact='safe')"])
def test_a_receiver_wants_to_know_first(project, folder, mark):
    result = project.run(
        f"""
{mark or "@pytest.mark.dut()"}
def test_files(files): files.remove("{folder}/lamedb")
{mark or "@pytest.mark.dut()"}
def test_restart(screens):
    with screens.stopped(): pass
""",
        kind="tv",
    )

    assert (folder / "lamedb").exists()
    if mark:
        result.assert_outcomes(failed=2)
        result.stdout.fnmatch_lines(['*say impact="reversible" in its mark*'])
    else:
        result.assert_outcomes(skipped=2)  # the core does not let it near a receiver
