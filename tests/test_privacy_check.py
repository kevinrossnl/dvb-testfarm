# SPDX-License-Identifier: GPL-2.0-or-later
"""The privacy check must refuse private data without repeating it.

This file is checked too. Text that must be refused is therefore put together
at run time, and the private words are invented ones with their own word list.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parent.parent
SCRIPT = PROJECT / "tools" / "privacy_check.py"

INTERNAL_ADDRESS = ".".join(("10", "20", "30", "40"))
OTHER_ADDRESS = ".".join(("8", "8", "4", "4"))
EMAIL = "someone" + "@" + "mail.invalid"
NOREPLY = "tester@users.noreply.github.com"
NICKNAME = "b" + "ox"


def run_check(directory, *arguments, stdin=None, env=None):
    env = {"DVB_TESTFARM_WORDS": "", **(env or {})}  # not the list of whoever runs the tests
    return subprocess.run(
        [sys.executable, str(SCRIPT), *arguments],
        cwd=directory,
        input=stdin,
        capture_output=True,
        encoding="utf-8",
        env=os.environ | env,
    )


class Project:
    """A small git repository with its own list of refused words."""

    def __init__(self, directory, words):
        self.directory = directory
        self.words = words
        self.git("init", "--quiet", "--initial-branch=main")
        self.commit("Start", "readme.txt", "Nothing special here.\n")

    def git(self, *arguments, **environment):
        subprocess.run(
            ["git", *arguments],
            cwd=self.directory,
            env=os.environ | environment,
            check=True,
            capture_output=True,
        )

    def write(self, name, content):
        path = self.directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            content = content.encode()
        path.write_bytes(content)

    def commit(self, message, name=None, content="", **environment):
        if name:
            self.write(name, content)
            self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "-m", message, **environment)

    def check(self, words=None):
        return run_check(self.directory, "--words", str(words or self.words))

    def check_forms(self):
        """Without a list of words, as on GitHub."""
        return run_check(self.directory)


@pytest.fixture(scope="session")
def words(tmp_path_factory):
    """A word list with invented words, made the way a contributor adds one."""
    directory = tmp_path_factory.mktemp("words")
    lines = []
    kinds = {"Zanzibar": "private", "Quux Valley": "private", "Ézo": "private", "Qi": "wording"}
    for word, kind in kinds.items():
        result = run_check(directory, "--hash", kind, stdin=word)
        assert result.returncode == 0, result.stderr
        lines.append(result.stdout)
    path = directory / "words.txt"
    path.write_text("# a comment\n\n" + "".join(lines))
    return path


@pytest.fixture
def project(tmp_path, monkeypatch, words):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "tester")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", NOREPLY)
    directory = tmp_path / "project"
    directory.mkdir()
    return Project(directory, words)


def assert_refused(result, *places, secret):
    assert result.returncode == 1, result.stdout + result.stderr
    for place in places:
        assert place in result.stdout
    assert secret.casefold() not in (result.stdout + result.stderr).casefold()


# Files


def test_clean_project_passes(project):
    result = project.check()

    assert result.returncode == 0, result.stdout + result.stderr
    assert "nothing found" in result.stdout


@pytest.mark.parametrize(
    "secret",
    [
        INTERNAL_ADDRESS,
        OTHER_ADDRESS,
        ".".join(("192", "168", "7", "9")),
        ".".join(("192", "168", "7")),
        "fd12" + ":3456::1",
        "fe80" + "::1",
        EMAIL,
        "zanzibar",
        "ZANZIBAR",
        "Quux valley",
        "ezo",
    ],
)
def test_private_data_in_a_file_is_refused_with_its_line(project, secret):
    project.write("notes/setup.txt", f"first line\nsee {secret}, please\n")

    assert_refused(project.check(), "notes/setup.txt:2:", secret=secret)


@pytest.mark.parametrize(
    "text",
    [
        "zanzibar_port",
        "my-zanzibar-2",
        "myZanzibarHost",
        "zanzibar2",
        "http://zanzibar.example.com",
        "quux_valley",
        "QuuxValley",
    ],
)
def test_private_word_inside_a_name_is_refused(project, text):
    project.write("code.py", text + "\n")

    assert project.check().returncode == 1


@pytest.mark.parametrize(
    "text",
    [
        "192.0.2.1 198.51.100.0/24 203.0.113.254",
        "127.0.0.1 and 0.0.0.0 and ::1",
        "2001:db8::5",
        "me@example.com me@tv.example.com",
        "tester@users.noreply.github.com noreply@github.com",
        "version 1.2.3 and 1.2.3.4.5 and 300.1.2.3",
        "values[1::2] at 12:34:56",
        "1:0:19:283D:3FB:1:C00000:0:0:0:",
        "uses: actions/checkout@v4.1.2",
        "zanzibarian",
    ],
)
def test_harmless_text_passes(project, text):
    project.write("notes.txt", text + "\n")

    result = project.check()

    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize("domain", ["example.com.invalid", "notexample.com"])
def test_lookalike_of_an_allowed_domain_is_refused(project, domain):
    project.write("notes.txt", f"me@{domain}\n")

    assert project.check().returncode == 1


def test_file_name_is_checked_and_not_repeated(project):
    project.write("docs/zanzibar.txt", "fine\n")

    assert_refused(project.check(), "file name", secret="zanzibar")


def test_match_in_a_file_with_a_private_name_does_not_repeat_the_name(project):
    project.write("zanzibar.txt", f"{EMAIL}\n")

    result = project.check()

    assert_refused(result, "file name", "e-mail", secret="zanzibar")


def test_utf16_text_is_read(project):
    project.write("notes.txt", "one\nZanzibar\n".encode("utf-16"))

    assert_refused(project.check(), "notes.txt:2:", secret="zanzibar")


def test_binary_file_is_named(project):
    project.write("picture.png", b"\x89PNG\x00\x01\x02")
    project.write("zanzibar.png", b"\x89PNG\x00\x01\x02")

    result = project.check()

    assert "not text: (name withheld), picture.png\n" in result.stdout
    assert "zanzibar" not in result.stdout


@pytest.mark.parametrize("secret", [INTERNAL_ADDRESS, EMAIL])
def test_text_in_a_binary_file_is_refused(project, secret):
    project.write("picture.png", b"\x89PNG\x00\x01\x02 made at " + secret.encode() + b"\x00\xff")

    assert_refused(project.check(), "picture.png: ", secret=secret)


@pytest.mark.parametrize("coding", ["utf-16-le", "utf-16-be", "utf-32"])
def test_other_codings_are_read(project, coding):
    project.write("notes.txt", "one line\nZanzibar\n".encode(coding))

    assert_refused(project.check(), "notes.txt:2:", secret="zanzibar")


def test_a_log_with_empty_bytes_is_read(project):
    project.write("messages.log", b"started\n\0\0\0\0\nsee " + INTERNAL_ADDRESS.encode() + b"\n")

    assert_refused(project.check(), "messages.log:3: a network address", secret=INTERNAL_ADDRESS)


def test_ignored_file_is_left_alone(project):
    project.commit("Ignore", ".gitignore", "local.txt\n")
    project.write("local.txt", "zanzibar\n")

    assert project.check().returncode == 0


# History


def test_removed_file_is_still_found_in_the_history(project):
    project.commit("Add", "old/setup.txt", "one\nzanzibar\n")
    project.git("rm", "--quiet", "old/setup.txt")
    project.commit("Remove")

    result = project.check()

    assert_refused(result, "commit ", "old/setup.txt:2:", secret="zanzibar")


def test_old_name_of_a_renamed_file_is_found(project):
    project.commit("Add", "zanzibar.txt", "same content\n")
    project.git("mv", "zanzibar.txt", "setup.txt")
    project.commit("Rename")

    assert_refused(project.check(), "commit ", "a file name", secret="zanzibar")


def test_change_made_in_a_merge_commit_is_found(project):
    project.git("switch", "--quiet", "--create", "side")
    project.commit("Side", "side.txt", "side\n")
    project.git("switch", "--quiet", "main")
    project.commit("Main", "main.txt", "main\n")
    project.git("merge", "--quiet", "--no-commit", "side")
    project.commit("Merge", "extra.txt", "zanzibar\n")
    project.git("rm", "--quiet", "extra.txt")
    project.commit("Remove")

    assert_refused(project.check(), "commit ", "extra.txt:1:", secret="zanzibar")


def test_address_git_made_up_from_the_computer_name_is_refused(project):
    project.commit("Change", GIT_AUTHOR_EMAIL="tester@computer")

    assert_refused(project.check(), ": author: an e-mail address", secret="tester@computer")


def test_other_branches_are_checked(project):
    project.git("switch", "--quiet", "--create", "side")
    project.commit("Add", "setup.txt", "zanzibar\n")
    project.git("switch", "--quiet", "main")

    assert project.check().returncode == 1


def test_commit_message_is_checked(project):
    project.commit("Fix\n\nfound on zanzibar")

    assert_refused(project.check(), "message, line 3", secret="zanzibar")


@pytest.mark.parametrize("role", ["author", "committer"])
@pytest.mark.parametrize(
    ("field", "secret"), [("NAME", "Zanzibar"), ("EMAIL", EMAIL), ("NAME", INTERNAL_ADDRESS)]
)
def test_author_and_committer_are_checked(project, role, field, secret):
    project.commit("Change", **{f"GIT_{role.upper()}_{field}": secret})
    project.commit("A later, clean commit")

    assert_refused(project.check(), f": {role}:", secret=secret)


def test_annotated_tag_is_checked(project):
    project.git("tag", "--annotate", "v1", "-m", "for zanzibar")

    assert_refused(project.check(), "tag", secret="zanzibar")


def test_shallow_clone_is_not_accepted(project, tmp_path):
    project.commit("Second")
    clone = tmp_path / "clone"
    project.git("clone", "--quiet", "--depth=1", project.directory.as_uri(), str(clone))

    result = run_check(clone, "--words", str(project.words))

    assert result.returncode == 2
    assert "whole history" in result.stderr


# What has a form of its own is found without any list


HARDWARE = ":".join(("a4", "5e", "60", "c1", "d2", "e3"))
LOCAL = "loc" + "al"


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (HARDWARE, "the hardware address of a device"),
        (HARDWARE.upper().replace(":", "-"), "the hardware address of a device"),
        (f"eth0 HWaddr {HARDWARE}  ", "the hardware address of a device"),
        (f"ping nas.{LOCAL}", "the name of a host"),
        (f"http://media-pc.la{'n'}:8080/x", "the name of a host"),
        (f"tv.fritz.{NICKNAME}", "the name of a host"),
        (f"server.home.ar{'pa'}.", "the name of a host"),
        (f"db.intern{'al'}", "the name of a host"),
        ("-----BEGIN " + "OPENSSH PRIVATE KEY-----", "a key or a login"),
        ("-----BEGIN " + "PRIVATE KEY-----\\n" + "MIIEvQIBADANBgkqhkiG", "a key or a login"),
        ("gh" + "p_" + "a1B2" * 9, "a key or a login"),
        ("github" + "_pat_" + "a1B2" * 9, "a key or a login"),
        ("gl" + "pat-" + "a1B2" * 5, "a key or a login"),
        ("AK" + "IA" + "ABCD" * 4, "a key or a login"),
        ("http://realname:" + "s3cretly" + "@tv.invalid/x", "a key or a login"),
        ("pass" + "word: geheim", "a password"),
        ("root_pass" + "word: geheim  # of the receiver", "a password"),
        ("pass" + "word = 'geheim'", "a password"),
        ("PASS" + "WORD=welkom01", "a password"),
        ('"api' + '_key": "9f8e7d6c"', "a password"),
        ("tok" + "en: 0123456789abcdef", "a password"),
        ("/ho" + "me/realname/dvb", "the home folder of a person"),
        ("C:" + "\\Users\\realname\\dvb", "the home folder of a person"),
    ],
)
def test_what_has_a_form_is_refused_without_a_list(project, text, reason):
    project.write("notes.txt", f"first line\n{text}\n")

    assert_refused(project.check_forms(), f"notes.txt:2: {reason}\n", secret=text)


@pytest.mark.parametrize(
    "text",
    [
        "00:00:5e:00:53:01 02:00:00:00:00:01 ff:ff:ff:ff:ff:ff 00:00:00:00:00:00",
        "at 12:34:56:78 or 1:0:19:28:3D:3F:B1:C0:00:00:",
        "self.local.x = threading.local()",
        "tv.example.local localhost local internal.txt",
        "-----BEGIN PUBLIC KEY-----",
        "re.compile('-----BEGIN [A-Z ]*PRIVATE KEY-----')",
        "http://me:hunter2@192.0.2.10/ http://me:word@example.com/",
        "password: {secret: TV_PASSWORD}",
        "PASSWORD=$PASSWORD token=${{ secrets.TOKEN }} token=token",
        "password: the login of the web page",
        "    password: Secret",
        "password: none",
        "Secret('KEY', 'TV_PASSWORD')",
        "/home/root/logs /home/example C:\\Users\\example",
    ],
)
def test_what_only_looks_like_it_passes(project, text):
    project.write("notes.txt", text + "\n")

    result = project.check_forms()

    assert result.returncode == 0, result.stdout


def test_a_note_in_git_is_checked(project):
    project.git("notes", "add", "-m", "found on zanzibar")

    assert_refused(project.check(), "commit ", secret="zanzibar")


# Wording


@pytest.mark.parametrize(
    "text",
    [
        f"restart the {NICKNAME}",
        f"two {NICKNAME}es",
        f"my_{NICKNAME} = 1",
        f"test{NICKNAME.title()} = 1",
        f"set-top {NICKNAME}",
        f"the {NICKNAME} type",
    ],
)
def test_nickname_for_a_receiver_is_refused(project, text):
    project.write("notes.txt", text + "\n")

    result = project.check_forms()

    assert_refused(result, "notes.txt:1:", "say 'device'", secret=NICKNAME)


@pytest.mark.parametrize(
    "text",
    [
        "toolbox checkbox mailbox sandbox Dreambox xbox",
        f"bounding {NICKNAME}, bounding-{NICKNAME}, bounding_{NICKNAME}es",
        f"Bounding{NICKNAME.title()}",
        f"black-{NICKNAME} test",
        f"Check{NICKNAME.title()} H{NICKNAME.title()}",
        f"works out of the {NICKNAME}",
        f"{NICKNAME}-sizing: border-{NICKNAME}",
        f"get{NICKNAME.title()}Type() {NICKNAME.title()}Info",
    ],
)
def test_ordinary_technical_terms_pass(project, text):
    project.write("notes.txt", text + "\n")

    result = project.check_forms()

    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize("text", ["made with Qi", "qi-made", "QI_NOTES"])
def test_wording_of_the_own_list_is_refused(project, text):
    project.commit(text)

    assert_refused(project.check(), "message, line 1: wording", secret=text)


@pytest.mark.parametrize("text", ["j'qi", "main qid rain", "QIT table"])
def test_words_that_look_like_a_short_one_pass(project, text):
    project.write("fr.po", text + "\n")

    result = project.check()

    assert result.returncode == 0, result.stdout


# The word list


def test_no_list_of_words_is_in_this_repository():
    """Not as hashes either: whoever tries a dictionary has the words within a minute."""
    names = subprocess.run(
        ["git", "ls-files", "-z"], cwd=PROJECT, capture_output=True, text=True
    ).stdout.split("\0")
    if names == [""]:
        pytest.skip("not a clone")
    line = re.compile(rb"^(private|wording|nickname) [0-9a-f]{64}\s*$", re.MULTILINE)
    files = [PROJECT / name for name in names if name]
    assert [str(path) for path in files if path.is_file() and line.search(path.read_bytes())] == []


def test_it_says_when_there_is_no_list_of_your_own(project):
    assert "no list of your own words" in project.check_forms().stdout
    assert "no list of your own words" not in project.check().stdout


@pytest.mark.parametrize("content", ["", "# nothing\n", "private zanzibar\n"])
def test_unusable_word_list_is_an_error(project, content):
    words = project.directory.parent / "bad.txt"
    words.write_text(content)

    result = project.check(words)

    assert result.returncode == 2
    assert "zanzibar" not in result.stderr


def test_missing_word_list_is_an_error(project):
    assert project.check(project.directory.parent / "missing.txt").returncode == 2


def test_the_list_comes_from_the_environment(project):
    project.write("notes.txt", "see zanzibar here\n")
    assert project.check_forms().returncode == 0

    result = run_check(project.directory, env={"DVB_TESTFARM_WORDS": str(project.words)})
    assert_refused(result, "notes.txt:1:", secret="zanzibar")
