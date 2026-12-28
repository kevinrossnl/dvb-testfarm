# SPDX-License-Identifier: GPL-2.0-or-later
"""The helper, a commit and a build of your own on a receiver that exists in a directory."""

import json
import subprocess

import pytest

from dvb_testfarm.needs import Impact, Need, Needs
from dvb_testfarm.outcome import NoResult
from dvb_testfarm.places.pc import Enigma2Error

HELPER = "usr/lib/enigma2/python/Plugins/Extensions/DvbTestfarm"
PYTHON = "usr/lib/enigma2/python"


def needs(*texts, impact=Impact.REVERSIBLE):
    return Needs(must=tuple(map(Need.parse, texts)), impact=impact)


def without_enigma2(receiver):
    own = ("proc/", "etc/enigma2/settings")
    return {name: data for name, data in receiver.everything().items() if not name.startswith(own)}


@pytest.fixture
def round(place, visit):
    def make(*texts, **settings):
        one = visit(place(**settings), needs(*texts))
        one.start()
        return one

    return make


def starts(receiver):
    path = receiver.home / "starts.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


# The helper


def test_python_inside_enigma2(receiver, round):
    before = without_enigma2(receiver)
    one = round("enigma2.python")
    dut = one.place

    assert (receiver.root / HELPER).is_dir()
    assert (receiver.root / HELPER / "socket").stat().st_mode & 0o077 == 0
    assert dut.python("result = [session, 6 * 7, '\u00e9']") == ["the session", 42, "\u00e9"]
    assert dut.python("pass") is None
    assert dut.python("result = 'x' * 1_000_000") == "x" * 1_000_000
    with pytest.raises(Enigma2Error, match="ZeroDivisionError"):
        dut.python("1 / 0")
    with pytest.raises(Enigma2Error, match="SystemExit"):
        dut.python("raise SystemExit")
    one.finish()

    assert not (receiver.root / HELPER).exists()
    assert without_enigma2(receiver) == before
    assert len(starts(receiver)) == 2  # with the helper, and again without
    assert one.remarks == []


def test_only_a_test_that_asks_gets_the_helper(receiver, round):
    one = round()
    with pytest.raises(RuntimeError, match="the need `enigma2.python`"):
        one.place.python("")
    assert not (receiver.root / HELPER).exists()
    one.finish()


def test_the_helper_needs_a_reversible_test(receiver, place):
    with pytest.raises(NoResult, match='state impact="reversible"'):
        place().prepare(needs("enigma2.python", impact=Impact.SAFE), "test_it")
    assert receiver.calls == []


def test_a_crash_is_noticed(round):
    one = round("enigma2.python")
    with pytest.raises(Enigma2Error, match="ended while it ran the code"):
        one.place.python("from fake_crash import crash; crash()")
    one.finish()


def test_a_crash_between_two_questions_is_noticed(round):
    one = round("enigma2.python")
    one.place.run(["init", "4"])
    one.place.run(["init", "3"])
    with pytest.raises(Enigma2Error, match="not by this test"):
        one.place.python("")
    assert one.place.python("result = 1") == 1
    one.place.restart()
    assert one.place.python("result = 2") == 2
    one.finish()


def test_an_enigma2_that_does_not_start_leaves_nothing(receiver, round, monkeypatch):
    from dvb_testfarm.places import receiver as module

    monkeypatch.setattr(module, "START_LIMIT", 0.1)
    before = without_enigma2(receiver)
    (receiver.home / "broken").touch()

    with pytest.raises(NoResult):
        round("enigma2.python")

    assert not (receiver.root / HELPER).exists()
    after = without_enigma2(receiver)
    assert {name: after[name] for name in before} == before


def test_a_setting_in_memory_does_not_stay(receiver, round):
    one = round("enigma2.python")
    one.place.python("from fake_config import config; config.values['config.x'] = '1'")
    one.place.restart()
    assert (
        one.place.python("from fake_config import config; result = config.values['config.x']")
        == "1"
    )
    one.finish()

    assert "config.x" not in (receiver.root / "etc/enigma2/settings").read_text()


# A build of your own


@pytest.fixture
def build(tmp_path):
    def make(**more):
        folder = tmp_path / "build"
        files = {
            "usr/bin/enigma2": "my enigma2",
            f"{PYTHON}/enigma.py": "my enigma.py",
            f"{PYTHON}/Components/About.pyc": "my About",
            f"{PYTHON}/New/Part.py": "a part that the image does not have",
            **more,
        }
        for name, text in files.items():
            if text is not None:
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                (folder / name).write_text(text)
        (folder / "usr/bin/enigma2").chmod(0o755)
        return folder

    return make


def test_a_build_with_its_parts(receiver, round, build):
    receiver.file(f"{PYTHON}/__pycache__/enigma.cpython-314.pyc", "old and compiled")
    receiver.file(f"{PYTHON}/Components/About.py", "a source that Python would take first")
    before = without_enigma2(receiver)
    one = round()

    one.place.install(build())

    assert starts(receiver) == [{"program": "my enigma2"}]
    assert (receiver.root / f"{PYTHON}/enigma.py").read_text() == "my enigma.py"
    assert (receiver.root / "usr/bin/enigma2").stat().st_mode & 0o777 == 0o755
    assert not (receiver.root / f"{PYTHON}/__pycache__/enigma.cpython-314.pyc").exists()
    assert not (receiver.root / f"{PYTHON}/Components/About.py").exists()
    # What Python writes next to a new file goes away as well.
    receiver.file(f"{PYTHON}/__pycache__/enigma.cpython-314.pyc", "new and compiled")
    receiver.file(f"{PYTHON}/New/__pycache__/Part.cpython-314.pyc", "new and compiled")
    receiver.file(f"{PYTHON}/Components/__pycache__/About.cpython-314.pyc", "new")
    receiver.file(f"{PYTHON}/New/Part.pyc", "new")
    one.finish()

    assert without_enigma2(receiver) == before
    assert starts(receiver)[-1] == {"program": "the enigma2 of the image"}
    assert not (receiver.root / f"{PYTHON}/New").exists()
    assert not (receiver.root / f"{PYTHON}/Components/__pycache__").exists()


def test_a_build_with_source_and_compiled(receiver, round, build):
    before = without_enigma2(receiver)
    one = round()
    one.place.install(build(**{f"{PYTHON}/enigma.pyc": "my enigma.pyc"}))
    for name in ("enigma.py", "enigma.pyc"):
        assert (receiver.root / PYTHON / name).read_text() == f"my {name}"
    one.finish()
    assert without_enigma2(receiver) == before


def test_a_build_without_what_belongs_to_it(receiver, round, build):
    one = round()
    with pytest.raises(ValueError, match="made together"):
        one.place.install(build(**{f"{PYTHON}/enigma.py": None}))
    one.finish()
    assert (receiver.root / "usr/bin/enigma2").read_text() == "the enigma2 of the image"


@pytest.mark.parametrize(
    "says",
    [
        "  libown.so.1 => not found",
        "/usr/bin/enigma2: error while loading shared libraries: libown.so.1:"
        " cannot open shared object file: No such file or directory",
    ],
)
def test_a_build_that_misses_a_library_does_not_start(receiver, round, build, says):
    before = without_enigma2(receiver)
    found = "  libc.so.6 => /lib/libc.so.6 (0x40c1e000)"
    script = f"#!/bin/sh\necho '{found}'\necho '{says}' >&2\nexit 127\n"
    loader = receiver.file("lib/ld-linux-armhf.so.3", script)
    loader.chmod(0o755)
    one = round()
    with pytest.raises(ValueError, match="does not have: libown.so.1"):
        one.place.install(build())
    assert starts(receiver) == []
    one.finish()

    loader.unlink()
    assert without_enigma2(receiver) == before


def test_a_file_that_is_left_is_named(receiver, round):
    one = round()
    receiver.file(f"{PYTHON}/left.pyc", "x")
    with pytest.raises(NoResult, match=f"installed:/{PYTHON}/left.pyc \\(new\\)"):
        one.finish()


# A commit


@pytest.fixture
def source(tmp_path):
    """A clone of enigma2 with one commit that changes, adds and removes Python."""
    folder = tmp_path / "enigma2"
    folder.mkdir()

    def git(*command):
        words = ["git", "-c", "user.name=a", "-c", "user.email=a@example.com", *command]
        done = subprocess.run(words, cwd=folder, check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def commit(files):
        for name, text in files.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink() if text is None else path.write_text(text)
        git("add", "-A")
        git("commit", "-q", "-m", "x")
        return git("rev-parse", "HEAD")

    git("init", "-q")
    about, old, new = (f"lib/python/{name}.py" for name in ("Components/About", "Old", "New"))
    first = commit({about: "1", old: "1", "lib/base/x.cpp": "1", "po/nl.po": "1"})
    second = commit({about: "2", old: None, new: "2", "po/nl.po": "2"})
    third = commit({about: "3", "lib/base/x.cpp": "3"})
    return folder, first, second, third


def test_a_commit_and_the_one_before(receiver, round, source):
    folder, first, second, _ = source
    receiver.file(f"{PYTHON}/Old.pyc", "Old of the image")
    before = without_enigma2(receiver)
    setting = {"enigma2_source": str(folder)}

    one = round(f"enigma2.commit={second[:10]}^", **setting)
    assert one.place.versions()["commit"] == first
    assert (receiver.root / f"{PYTHON}/Components/About.py").read_text() == "1"
    # Python would take this one for that of the source, and in many images it writes it here.
    assert not (receiver.root / f"{PYTHON}/Components/About.pyc").exists()
    receiver.file(f"{PYTHON}/Components/About.pyc", "compiled again")
    assert (receiver.root / f"{PYTHON}/Old.py").read_text() == "1"
    assert not (receiver.root / f"{PYTHON}/New.py").exists()
    one.finish()
    assert without_enigma2(receiver) == before

    two = round(f"enigma2.commit={second[:10]}", "enigma2.python", **setting)
    assert two.place.versions()["commit"] == second
    assert (receiver.root / f"{PYTHON}/Components/About.py").read_text() == "2"
    assert (receiver.root / f"{PYTHON}/New.py").read_text() == "2"
    assert not (receiver.root / f"{PYTHON}/Old.pyc").exists()
    assert two.place.python("result = 1") == 1
    two.finish()
    assert without_enigma2(receiver) == before


@pytest.mark.parametrize(
    ("revision", "why"),
    [("third", "more than Python.*lib/base/x.cpp"), ("0123456789", "not in the clone")],
)
def test_a_commit_that_cannot(receiver, place, source, revision, why):
    folder, *_, third = source
    revision = third if revision == "third" else revision
    with pytest.raises(NoResult, match=why):
        place(enigma2_source=str(folder)).prepare(needs(f"enigma2.commit={revision}"), "test_it")
    assert receiver.calls == []


def test_a_commit_needs_the_source(place):
    need = Need.parse("enigma2.commit=0123456789")
    assert not place().has(need)
    assert place(enigma2_source="/none").has(need)
    with pytest.raises(NoResult, match="must name a clone"):
        place(enigma2_source="/none").prepare(needs(need.text), "test_it")
