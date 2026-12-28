# SPDX-License-Identifier: GPL-2.0-or-later
"""The public version passes the privacy check, and secrets are in no version."""

import base64
import json
import re
import secrets
import subprocess
import sys
from pathlib import Path

import pytest

from dvb_testfarm.config import Device
from dvb_testfarm.report.cases import Case, Round
from dvb_testfarm.report.public import make_public, private_words

TOOLS = Path(__file__).resolve().parents[2] / "tools"
WORD = "sandcastle"  # invented; it stands for the name of a room
HOST = "tv-hidden.home.example.net"
# In parts, so that the privacy check does not find them in this file.
ADDRESS = ".".join(["192", "168", "7", "31"])
MAIL = "somebody" + "@" + "provider.example.net"

TEST = """
from dvb_testfarm.report import evidence
PRIVATE = "WORD HOST ADDRESS MAIL http://ADDRESS/web?token=abcdef"

@pytest.mark.dut("tuners>=1", impact="safe")
def test_menu_WORD_with_a_name_that_is_longer_than_forty_characters(dut):
    evidence.step("open " + PRIVATE)
    evidence.log("zap " + PRIVATE, "error " + PRIVATE)
    evidence.compare("settings " + PRIVATE, PRIVATE, "")
    evidence.measure("zap " + PRIVATE, before=[1, 2], after=[3], unit="s")
    evidence.picture("menu " + PRIVATE, PICTURE)
    print("printed " + PRIVATE)
    raise OSError("cannot reach " + PRIVATE)

@pytest.mark.parametrize("name", [PRIVATE])
def test_parameter(name): assert not name

@pytest.mark.dut("tuners>=9")
def test_skipped(dut): pass

def test_skips_itself(): pytest.skip(PRIVATE)

@pytest.mark.dut("busy")
def test_busy(dut): pass
"""


def private_word(text):
    done = subprocess.run(
        [sys.executable, TOOLS / "privacy_check.py", "--hash=private"],
        input=text,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


def privacy_check(folder, words, name):
    """Run the real check on a repository with only this file in it."""
    repository = folder / f"check-{name}"
    repository.mkdir()
    (repository / name).write_bytes((folder / "out" / name).read_bytes())
    for command in (
        ["init", "-q", "-b", "main"],
        ["add", "."],
        [
            *("-c", "user.name=somebody", "-c", "user.email=somebody@example.com"),
            *("-c", "commit.gpgsign=false", "commit", "-qm", "Add a report"),
        ],
    ):
        subprocess.run(["git", *command], cwd=repository, check=True)
    return subprocess.run(
        [sys.executable, TOOLS / "privacy_check.py", f"--words={words}"],
        cwd=repository,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def private_round(farm):
    settings = {"journal": str(farm.path / "journal.txt")}
    farm.device(
        WORD,
        kind="tv",
        address=HOST,
        role="free",
        properties={"tuners": 2},
        model="Example 4K",
        settings=settings,
        script={
            "versions": {
                "version": "7.6+git30012+abcdef1234-r0",
                "image": "openATV 7.6",
                "commit": "abcdef1234",
                "drivers": "20260101",
            },
            "logs": {"enigma2": f"{WORD}: login at {ADDRESS} failed\n{MAIL}\n"},
            "remarks": [f"new error in messages: {HOST}"],
        },
    )
    farm.device(
        "hidden-5", settings=settings, properties={"busy": True}, script={"prepare": "busy"}
    )
    test = TEST.replace("PICTURE", "bytes.fromhex(" + repr(picture().hex()) + ")")
    for name, value in (("WORD", WORD), ("HOST", HOST), ("ADDRESS", ADDRESS), ("MAIL", MAIL)):
        test = test.replace(name, value)
    test = test.replace("[PRIVATE])", "[PRIVATE], ids=[PRIVATE.split()[0]])")
    farm.run(test, "--dut-report=out", "--dut-impact=safe")
    return farm.path


def picture():
    from .test_evidence import png

    return png()


def test_public_version_passes_the_privacy_check(private_round):
    words = private_round / "words.txt"
    words.write_text(private_word(WORD))

    for name in ("public.html", "statement.md"):
        done = privacy_check(private_round, words, name)
        assert done.returncode == 0, f"{name}: {done.stdout}{done.stderr}"
    # The same check does find the private things in the private version.
    done = privacy_check(private_round, words, "report.html")
    assert done.returncode == 1
    for reason in ("a private word", "a network address", "an e-mail address"):
        assert reason in done.stdout


def test_public_version_still_says_what_matters(private_round):
    public = (private_round / "out/public.html").read_text()
    text = (private_round / "out/statement.md").read_text()

    for name in (WORD, HOST, "tv-hidden", ADDRESS, MAIL, "hidden-5", "printed", "12:30"):
        assert name not in public and name not in text, name
    assert "<img" not in public and "data:image" not in public
    assert "1 picture, 2 whole logs, 1 comparison, 1 remark" in public
    assert "OSError: cannot reach *** ***" in public
    assert "_with_a_name_that_is_longer_than_forty_characters" in public
    assert (
        "- Example 4K (tv), image openATV 7.6, version 7.6+git30012+abcdef1234-r0,"
        " commit abcdef1234, drivers 20260101: 1 failed\n"
    ) in text
    assert (
        "test_skipped (skipped: no suitable device was available; the test needs tuners>=9)" in text
    )
    assert "test_busy (no result: busy)" in text


SECRET = """
import base64, logging, os
from dvb_testfarm.report import evidence
from dvb_testfarm.secrets import hide

@pytest.mark.parametrize("fails", [False, True])
def test_it(dut, fails, request):
    late = os.environ["LATE"]
    for text in (dut.device.settings["password"].reveal(), late):
        evidence.step("type " + text)
        evidence.log(text, "password=" + text)
        evidence.log("other", base64.b64encode(text.encode()).decode())
        evidence.compare(text, "a=" + text, "b=" + text)
        evidence.measure(text, before=[1], after=[2], unit=text)
        evidence.pictures(text, {text: PICTURE})
        print("printed", text)
        logging.getLogger("x").error("logged %s", text)
    hide(late)  # known as a secret only after it was handed over
    assert not fails, text
"""


@pytest.mark.parametrize("count", [1, 2])
def test_secrets_are_in_no_file(farm, count):
    fake, late = (secrets.token_urlsafe(12) + "'" + secrets.token_urlsafe(6) for _ in range(2))
    farm.setenv("TV_PASSWORD", fake)
    farm.setenv("LATE", late)
    farm.device(
        "desk",
        settings={"password": {"secret": "TV_PASSWORD"}},
        script={"logs": {"enigma2": f"password={fake}"}, "remarks": [f"saw {fake}"]},
    )
    from .test_evidence import chunk, png

    data = png(chunk(b"tEXt", b"Comment\0" + fake.encode()), after=late.encode())
    test = SECRET.replace("PICTURE", f"bytes.fromhex({data.hex()!r})")
    for _ in range(count):  # the second time the history is read too
        farm.run(test, "--dut-report=out", "--dut-history=history")

    files = {path.name: path.read_text() for path in (farm.path / "out").iterdir()}
    files["history"] = (farm.path / "history").read_text()
    assert files.keys() == {"report.html", "public.html", "statement.md", "history"}
    page = files["report.html"]
    assert "***" in page and "***" in files["public.html"]
    pictures = re.findall(r"base64,([^\"]+)", page)
    assert len(pictures) == 4
    texts = [*files.values(), *(base64.b64decode(one).decode("latin-1") for one in pictures)]
    for value in (fake, late):
        parts = [value, *value.split("'"), json.dumps(value)[1:-1]]
        parts += [value.replace("'", "&#x27;"), base64.b64encode(value.encode()).decode()]
        # Without the value in the message: that would show it after all.
        assert any(part in text for part in parts for text in texts) is False


def test_the_command_of_a_replay_has_no_options():
    """They name the devices of this household, and folders on this computer."""
    command = (
        "python -m dvb_testfarm.replay 0123abc 'replays/a b.py' --dut=hidden"
        " --dut-config=/srv/smith/devices.yaml"
    )
    case = Case("test_a[before]", "failed", command=command)

    public = make_public(Round("2026-01-01", "1.0", cases=[case]), [])

    assert public.cases[0].command == "python -m dvb_testfarm.replay 0123abc 'replays/a b.py'"


def test_a_change_that_is_not_published_has_no_path():
    path = "2773339113+/srv/smith/fix.diff"
    case = Case(
        "test_a[before]",
        "skipped",
        reason=f"no place fits this test: enigma2.commit={path}",
        commit="a" * 40 + "+fedcba987654",
        needs=[f"enigma2.commit={path}"],
        command=f"python -m dvb_testfarm.replay {path} test_a.py --dut=hidden",
    )

    (case,) = make_public(Round("2026-01-01", "1.0", cases=[case]), []).cases

    assert case.needs == ["enigma2.commit=2773339113+DIFF"]
    assert case.command == "python -m dvb_testfarm.replay 2773339113+DIFF test_a.py"
    assert case.commit == "aaaaaaaaaaaa+fedcba987654"
    assert "smith" not in repr(case)


def test_the_owner_and_an_address_of_your_own(tmp_path):
    device = Device(name="desk", kind="tv", settings={"owner": "aunt jo"})
    words = private_words([device], tmp_path)
    assert "aunt jo" in words
    known, own = "https://github.com/example/drivers/issues/12", "https://git.example.net/x/12"
    for reference, shown in ((known, known), (own, "")):
        case = Case("test_it", "failed", reference=reference, expected="x")
        (public,) = make_public(Round("2026-01-01", "1.0", cases=[case]), words).cases
        assert public.reference == shown
        assert own not in public.expected
