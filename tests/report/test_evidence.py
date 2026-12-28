# SPDX-License-Identifier: GPL-2.0-or-later
"""How a place or a test hands evidence to the report."""

import secrets
import struct
import zlib

import pytest

from dvb_testfarm.report import evidence
from dvb_testfarm.secrets import Hidden


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(*extra, after=b""):
    """A picture of one red pixel, with extra chunks before the pixels."""
    head = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    body = chunk(b"IDAT", zlib.compress(b"\0\xff\0\0"))
    return evidence.PNG + head + b"".join(extra) + body + chunk(b"IEND", b"") + after


def segment(marker, data):
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(data) + 2) + data


def jpeg(*extra, after=b""):
    scan = segment(0xDA, b"\1\1\0\0\x3f\0") + b"pixels\xff\0\xff\xd0more"
    return b"\xff\xd8" + b"".join(extra) + segment(0xDB, b"\0" * 65) + scan + b"\xff\xd9" + after


@pytest.fixture
def kept(monkeypatch):
    """What one test hands over, with a clean list of secrets."""
    monkeypatch.setattr(evidence, "HIDDEN", Hidden())
    recorder = evidence.Recorder()
    monkeypatch.setattr(evidence, "RECORDER", recorder)
    recorder.begin()
    return recorder.found


def test_every_kind_is_kept_in_order(kept):
    evidence.step("press MENU")
    evidence.log("crash", "line")
    evidence.compare("settings", "a=1", "a=2")
    evidence.measure("open the menu", before=[0.5, 0.6], after=[0.1], unit="s")
    evidence.picture("the menu", png())
    evidence.pictures("the menu", {"before": png(), "after": jpeg()})

    assert [one["is"] for one in kept] == [
        "step",
        "log",
        "comparison",
        "measurement",
        "pictures",
        "pictures",
    ]
    assert kept[0]["text"] == "press MENU"
    assert kept[3]["before"] == [0.5, 0.6]
    assert [part["label"] for part in kept[5]["parts"]] == ["before", "after"]
    assert [part["type"] for part in kept[5]["parts"]] == ["image/png", "image/jpeg"]


def test_nothing_is_kept_without_a_report(monkeypatch):
    recorder = evidence.Recorder()
    monkeypatch.setattr(evidence, "RECORDER", recorder)

    evidence.step("press MENU")

    assert recorder.found is None


@pytest.mark.parametrize(
    "wrong",
    [
        lambda: evidence.picture("a", b"GIF89a"),
        lambda: evidence.picture("a", png()[:40]),
        lambda: evidence.picture("a", jpeg()[:30]),
        lambda: evidence.picture("a", "a.png"),
        lambda: evidence.pictures("a", {}),
        lambda: evidence.log("a", b"bytes"),
        lambda: evidence.step(""),
        lambda: evidence.measure("a", before=[], after=[1], unit="s"),
        lambda: evidence.measure("a", before=[1], after=["1"], unit="s"),
        lambda: evidence.measure("a", before=[1], after=[float("nan")], unit="s"),
    ],
)
def test_a_mistake_shows_also_without_a_report(monkeypatch, wrong):
    monkeypatch.setattr(evidence, "RECORDER", evidence.Recorder())

    with pytest.raises((TypeError, ValueError)):
        wrong()


def test_only_the_pixels_of_a_picture_are_kept(kept):
    hidden = b"made by somebody"
    evidence.picture("png", png(chunk(b"tEXt", b"Author\0" + hidden), after=hidden))
    evidence.picture("exif", png(chunk(b"eXIf", hidden), chunk(b"gAMA", b"\0\1\x86\xa0")))
    evidence.picture("jpeg", jpeg(segment(0xE1, hidden), segment(0xFE, hidden), after=hidden))

    data = [one["parts"][0]["data"] for one in kept]
    assert [hidden in one for one in data] == [False, False, False]
    assert data[0] == png()
    assert data[1] == png(chunk(b"gAMA", b"\0\1\x86\xa0"))
    assert data[2] == jpeg()


def test_secrets_are_hidden_when_handed_over(kept):
    fake = secrets.token_hex(8)
    evidence.HIDDEN.add(fake)
    evidence.step(f"type {fake}")
    evidence.log(f"log {fake}", f"password={fake}")
    evidence.compare(fake, f"a={fake}", f"b={fake}")
    evidence.measure(fake, before=[1], after=[1], unit=fake)
    evidence.pictures(fake, {fake: png()})

    assert (fake in repr(kept)) is False
    assert "***" in repr(kept[0]) and "***" in repr(kept[-1])
