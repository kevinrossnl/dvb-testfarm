# SPDX-License-Identifier: GPL-2.0-or-later
"""The small programs in C of docker/image, compiled for this computer."""

import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

RECIPE = Path(__file__).resolve().parents[2] / "docker/image"
MEMORY = 32 << 20
MAGIC = 0x44544653

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux") or not shutil.which("gcc"), reason="needs Linux and gcc"
)


def compiled(folder, name, *options):
    program = folder / name
    source = RECIPE / f"{name}.c"
    subprocess.run(["gcc", "-Wall", "-Werror", *options, "-o", program, source], check=True)
    return program


@pytest.fixture(scope="module")
def limit(tmp_path_factory):
    program = compiled(tmp_path_factory.mktemp("limit"), "limit")

    def run(*words):
        return subprocess.run([program, *words], capture_output=True, text=True, input="given")

    return run


def test_limit_passes_everything_on(limit):
    done = limit("30", "sh", "-c", "cat; echo wrong >&2; exit 7")

    assert (done.returncode, done.stdout, done.stderr) == (7, "given", "wrong\n")


def test_limit_stops_what_the_command_started_too(limit, tmp_path):
    started = time.monotonic()
    done = limit("0.5", "sh", "-c", f"(sleep 3; touch {tmp_path}/late) & sleep 60")

    assert done.returncode == 128 + 9
    # The one in the background still had the output of this one, so it is gone too.
    assert time.monotonic() - started < 50
    assert not (tmp_path / "late").exists()


def test_limit_names_a_command_that_is_not_there(limit):
    done = limit("30", "no-such-program")

    assert done.returncode == 127
    assert done.stderr == "no-such-program: No such file or directory\n"


@pytest.fixture
def screen(tmp_path):
    """Return what picture.c makes of a pretended screen of 2 x 1, with two pages."""
    memory = tmp_path / "fb0"
    program = compiled(tmp_path, "picture", f'-DSCREEN="{memory}"')

    def show(pixels, *shown):
        with memory.open("wb") as file:
            file.write(pixels)
            file.truncate(MEMORY + 4096)
            file.seek(MEMORY)
            file.write(struct.pack("<5I", *shown))
        return subprocess.run([program], capture_output=True)

    return show


def test_picture_of_the_visible_page(screen):
    # Blue, green, red and opacity.
    first = bytes(8)
    second = bytes((10, 20, 30, 255)) + bytes((200, 100, 0, 51))

    done = screen(first + second, MAGIC, 2, 1, 8, 1)

    assert done.stdout == b"2 1\n" + bytes((30, 20, 10)) + bytes((0, 20, 40))


@pytest.mark.parametrize(
    "shown",
    [
        (0, 0, 0, 0, 0),  # nothing drawn yet
        (MAGIC, 2, 1, 4, 0),  # a row does not fit
        (MAGIC, 2, 4000, 65536, 0),  # more than there is
    ],
)
def test_no_picture(screen, shown):
    done = screen(b"", *shown)

    assert done.returncode == 1
    assert done.stderr == b"enigma2 has not used the screen yet\n"
