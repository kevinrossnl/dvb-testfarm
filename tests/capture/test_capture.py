# SPDX-License-Identifier: GPL-2.0-or-later
"""What a test gets, and that real pictures stay private."""

import os
import stat
import sys

import pytest
from PIL.PngImagePlugin import PngInfo

from dvb_testfarm.modules import capture
from dvb_testfarm.modules.capture import Capture, PretendSource, Shot, State, Store, main

from . import pictures as made

MENU, BLACK = made.jpeg(made.menu()), made.jpeg(made.even(0))
FILM = [made.jpeg(made.film(step)) for step in range(4)]
HOUR = 3600
NOW = 1_800_000_000

MODULE = 'pytest_plugins = ["dvb_testfarm.modules.capture"]\n'
SOURCE = (
    MODULE
    + """
from pathlib import Path
import pytest
from dvb_testfarm.modules.capture import PretendSource, Store

class Fake(PretendSource):
    def close(self):
        print("the source is closed")

@pytest.fixture(scope="session")
def capture_source():
    return Fake([Path("real.jpg").read_bytes()])

@pytest.fixture(scope="session")
def capture_store():
    return Store(Path("kept"), keep_hours=1)
"""
)


class Clock:
    def __init__(self):
        self.now = float(NOW)

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "kept")


@pytest.fixture
def look_at(store):
    def make(*pictures, allowed=lambda: None):
        clock = Clock()
        return Capture(PretendSource(pictures), store, allowed, clock, clock.sleep)

    return make


def files(store):
    return sorted(path.name for path in store.folder.iterdir()) if store.folder.exists() else []


# In a test


def test_look_and_watch(look_at):
    assert look_at(MENU).look().state is State.PICTURE
    assert look_at(None).look().state is State.NO_SIGNAL
    seen = look_at(*FILM).watch(seconds=1.5)
    assert (seen.state, len(seen.shots), seen.seconds) == (State.MOVING, 4, 1.5)
    assert look_at(*FILM).watch(seconds=8).state is State.FROZEN


def test_a_watch_keeps_one_picture_of_every_fault(look_at, store):
    seen = look_at(FILM[0], BLACK, BLACK, None, FILM[1])
    result = seen.watch(seconds=3)

    assert result.state is State.NO_SIGNAL
    assert "no signal in 1, black in 2" in str(result)
    (name,) = files(store)  # there is no picture of no signal
    assert any(note.endswith(name) and "black" in note for note in seen.notes)


def test_a_good_watch_keeps_its_last_picture(look_at, store):
    look_at(*FILM).watch(seconds=1.5)

    (name,) = files(store)
    assert (store.folder / name).stat().st_size == pytest.approx(len(FILM[-1]), abs=100)


def test_wait_for(look_at, monkeypatch):
    # `wait_until` has a clock of its own.
    assert look_at(None, BLACK, MENU).wait_for(every=0).state is State.PICTURE
    assert look_at(MENU, None).wait_for("no signal", every=0).state is State.NO_SIGNAL
    with pytest.raises(AssertionError, match="waited 0 s for picture on HDMI.*black"):
        look_at(BLACK).wait_for(timeout=0, every=0)
    with pytest.raises(ValueError, match="use `watch`"):
        look_at(MENU).wait_for("still")


def test_wait_for_motion(look_at):
    look_at(BLACK, None, FILM[0], FILM[0], FILM[1]).wait_for_motion()
    with pytest.raises(AssertionError, match="nothing moved in 3 s"):
        look_at(MENU).wait_for_motion(timeout=3)
    # From black to a menu is no motion.
    with pytest.raises(AssertionError, match="nothing moved"):
        look_at(BLACK, MENU).wait_for_motion(timeout=3)


def test_compare(look_at):
    screenshot = made.png(made.menu(size=(1280, 720)))

    assert not look_at(MENU).compare(screenshot)
    assert look_at(FILM[0]).compare(screenshot)
    with pytest.raises(AssertionError, match="no signal"):
        look_at(None).compare(screenshot)


def test_a_source_that_calls(store):
    """Such as `dut.picture`, to try a test without hardware."""
    assert Capture(PretendSource(lambda: MENU), store).look().state is State.PICTURE
    with pytest.raises(ValueError):
        PretendSource([])


# Privacy


def test_only_the_user_can_read_them(store):
    old = os.umask(0)
    try:
        name = store.save(Shot(MENU, NOW))
    finally:
        os.umask(old)

    assert name.startswith("20270115T080000Z-") and name.endswith(".jpg")
    if sys.platform != "win32":
        assert stat.S_IMODE(store.folder.stat().st_mode) == 0o700
        assert stat.S_IMODE((store.folder / name).stat().st_mode) == 0o600


def test_texts_in_the_file_are_not_kept(store):
    import io

    info, data = PngInfo(), io.BytesIO()
    info.add_text("Location", "somewhere private")
    made.menu(size=(640, 360)).save(data, "png", pnginfo=info)
    assert b"somewhere private" in data.getvalue()

    name = store.save(Shot(data.getvalue()))
    assert b"somewhere private" not in (store.folder / name).read_bytes()


def test_deleted_after_the_time(store):
    old = store.save(Shot(MENU, NOW - 24 * HOUR))
    new = store.save(Shot(MENU, NOW - 23 * HOUR))
    future = store.save(Shot(MENU, NOW + 100 * HOUR))
    (store.folder / "mine.jpg").write_bytes(b"not ours")

    assert store.clean(NOW) == 2
    assert files(store) == sorted([new, "mine.jpg"])
    assert old != future


def test_another_time(tmp_path):
    store = Store(tmp_path / "kept", keep_hours=0.5)
    store.save(Shot(MENU, NOW - HOUR))
    kept = store.save(Shot(MENU, NOW))

    assert store.clean(NOW) == 1
    assert files(store) == [kept]


def test_keep_nothing(tmp_path):
    store = Store(tmp_path / "kept", keep_hours=0)

    assert store.save(Shot(MENU)) is None
    assert not store.folder.exists()
    for wrong in (-1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            Store(tmp_path, keep_hours=wrong)


def test_not_in_git(tmp_path):
    (tmp_path / ".git").mkdir()
    with pytest.raises(ValueError, match="git repository"):
        Store(tmp_path / "deep/kept")


def test_the_default_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    assert Store().folder == (tmp_path / "dvb-testfarm/captures").resolve()
    assert Store().keep_hours == 24


def test_clean_on_the_command_line(store, capsys):
    store.save(Shot(MENU, NOW - 10_000 * HOUR))
    store.save(Shot(MENU))

    assert main([f"--folder={store.folder}", "clean"]) == 0
    assert "deleted because of their age: 1" in capsys.readouterr().out
    assert len(files(store)) == 1


def test_a_shot_does_not_show_itself():
    assert repr(Shot(MENU)) == f"<Shot: {len(MENU)} bytes>"
    assert "bytes" not in repr(capture.assess([Shot(MENU, 0), Shot(MENU, 1)]))


# In pytest


def test_off_by_default(farm):
    farm.device("desk")
    result = farm.run("def test_it(dut, capture): pass")

    result.stdout.fnmatch_lines(["*fixture 'capture' not found*"])


def test_skipped_without_a_source(farm):
    farm.device("desk")
    farm.run(MODULE + "def test_it(dut, capture): pass")

    case = farm.cases["it"]
    assert case.outcome == "skipped"
    assert "no source of real pictures is connected" in case.message
    assert "desk prepare" not in farm.journal


def test_a_device_can_forbid_it(farm):
    farm.device("desk", forbidden=["capture"])
    (farm.path / "real.jpg").write_bytes(MENU)
    farm.run(SOURCE + "def test_it(dut, capture): capture.look()")

    assert farm.cases["it"].outcome == "failed"
    assert "desk forbids capture" in farm.cases["it"].message


def test_the_report_has_no_real_picture(farm):
    farm.device("desk")
    (farm.path / "real.jpg").write_bytes(MENU)
    kept = Store(farm.path / "kept")
    kept.save(Shot(MENU, NOW - 10_000 * HOUR))
    farm.run(
        SOURCE
        + """
def test_it(dut, capture):
    seen = capture.watch(seconds=0, every=0)
    assert seen.state == "moving", seen
""",
        "--dut-report=out",
    )

    assert farm.cases["it"].outcome == "failed"
    assert "still: 3 pictures in" in farm.cases["it"].message
    (name,) = files(kept)  # the old one is gone
    report, public = (
        (farm.path / "out" / one).read_text() for one in ("report.html", "public.html")
    )
    assert name in report
    assert "the source is closed" in report
    assert "still: 3 pictures in" in public
    for text in (report, public, (farm.path / "out/statement.md").read_text()):
        assert "data:image" not in text and "<img" not in text
