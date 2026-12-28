# SPDX-License-Identifier: GPL-2.0-or-later
"""Which tests belong to a change."""

import subprocess

import pytest

from dvb_testfarm.select import changed_in, covers, main, select


@pytest.fixture
def tests(tmp_path):
    """Three test files: about menus, about C++ and about nobody knows what."""
    files = {
        "test_menu.py": 'COVERS = ["lib/python/Screens/Menu.py"]\n',
        "t07_names.py": 'COVERS = ("lib/dvb/*.cpp", "lib/python/python_service.i")\n',
        "test_other.py": "import nothing_like_this\n",
        "helper.py": "raise SystemExit\n",
    }
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    return tmp_path


def chosen(tests, capsys, *changed):
    assert main([str(tests), "--files", *changed]) == 0
    out = capsys.readouterr()
    return {line.rpartition("/")[2] for line in out.out.splitlines()}, out.err


def test_the_file_that_changed(tests, capsys):
    names, why = chosen(tests, capsys, "lib/python/Screens/Menu.py")

    assert names == {"test_menu.py", "test_other.py"}
    assert "covers lib/python/Screens/Menu.py" in why
    assert "does not say what it covers" in why


def test_a_pattern(tests, capsys):
    assert chosen(tests, capsys, "lib/dvb/db.cpp")[0] == {"t07_names.py", "test_other.py"}


def test_what_no_test_notices(tests, capsys):
    assert chosen(tests, capsys, "po/nl.po", "README.md")[0] == set()


def test_what_can_break_everything(tests, capsys):
    names, why = chosen(tests, capsys, "po/nl.po", "lib/base/ebase.cpp")

    assert names == {"test_menu.py", "t07_names.py", "test_other.py"}
    assert "lib/base/ebase.cpp can change everything" in why


@pytest.mark.parametrize("value", ["[]", "'one text'", "[1]", "[name]", '[""]'])
def test_a_list_that_is_no_list(tests, capsys, value):
    (tests / "test_menu.py").write_text(f"COVERS = {value}\n")

    assert main([str(tests), "--files", "x.py"]) == 2
    assert "COVERS must be a list" in capsys.readouterr().err


def test_a_test_that_is_not_there(tests, capsys):
    assert main([str(tests / "nothing"), "--files", "x.py"]) == 2
    assert "not found" in capsys.readouterr().err


def test_a_commit(tests, tmp_path, capsys):
    clone = tmp_path / "clone"
    clone.mkdir()

    def git(*words):
        name = ["-c", "user.name=x", "-c", "user.email=x", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", "-C", str(clone), *name, *words], check=True, capture_output=True)

    git("init")
    (clone / "old name.py").write_text("one\n" * 20)
    git("add", ".")
    git("commit", "-m", "first")
    git("mv", "old name.py", "new.py")
    git("commit", "-m", "second")

    assert changed_in(clone, "HEAD") == ["new.py", "old name.py"]
    assert changed_in(clone, "HEAD~1") == ["old name.py"]
    assert main([str(tests), "--repo", str(clone), "--commit", "nothing"]) == 2
    assert main([str(tests), "--repo", str(clone), "--commit=--output=x"]) == 2
    assert not (tmp_path / "x").exists()


def test_needs_one_way_to_say_what_changed(tests):
    for more in ([], ["--repo", "x"], ["--files", "a", "--repo", "x", "--commit", "y"]):
        with pytest.raises(SystemExit):
            main([str(tests), *more])


def test_the_replays_say_what_they_cover():
    """At least those that this package names in its documentation."""
    from pathlib import Path

    replays = Path(__file__).resolve().parents[2] / "replays"
    without = [path.name for path in replays.glob("t0[1-9]_*.py") if covers(path) is None]

    assert without == []
    menu = select([str(path) for path in replays.glob("t0*.py")], ["lib/python/Screens/Menu.py"])
    assert [name.rpartition("/")[2] for name in menu] == ["t02_shutdown_menu_number_key.py"]
