#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Refuse private data in the files and in the whole history of this repository.

Usage:
    python tools/privacy_check.py
    python tools/privacy_check.py --words FILE      (your own words as well)
    python tools/privacy_check.py --hash private    (reads the word from stdin)

A match is reported with its place, never with the text that was found: the
output of this check may be public.

It knows by itself what has a form: addresses, names of hosts, keys, passwords. It
cannot know the names of your people, places and hosts. No list of them is in this
repository, for a hash of a common word is guessed within a minute. Keep your own list
elsewhere, and name it with --words or in the environment variable DVB_TESTFARM_WORDS.

Exit status: 0 nothing found, 1 something found, 2 the check could not run.
"""

import argparse
import codecs
import functools
import hashlib
import ipaddress
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

REASONS = {
    "private": "a private word",
    "wording": "wording this project does not use",
}
NICKNAME_REASON = "a nickname for a receiver; say 'device'"

ALLOWED_NETWORKS = [
    ipaddress.ip_network(network)
    for network in (
        "192.0.2.0/24",  # the three documentation ranges of RFC 5737
        "198.51.100.0/24",
        "203.0.113.0/24",
        "127.0.0.0/8",  # this computer: the same for everybody
        "0.0.0.0/32",
    )
]
ALLOWED_MAIL_DOMAIN = re.compile(r"(users\.noreply\.github\.com|(.+\.)?example\.com)")

IPV4 = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?!\d|\.\d)")
IPV4_START = re.compile(r"(?<![\d.])192\.168\.\d{1,3}(?!\d|\.\d)")
IPV6 = re.compile(r"(?<![\w:])[0-9A-Fa-f]{1,4}:[0-9A-Fa-f:]*:[0-9A-Fa-f:]*")
MAIL = re.compile(r"[\w.+%-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")

# Names that only mean something in one network. "fritz.b" + "ox" is that of a router.
HOST = re.compile(
    r"(?<![\w.-])((?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+)"
    r"(?:local|lan|localdomain|internal|intranet|home\.arpa|fritz\.b"
    r"ox)(?![\w-]|\.\w|\()",
    re.IGNORECASE,
)
IN_CODE = {"self", "cls", "threading", "os", "sys"}  # self.local is no host

MAC = re.compile(
    r"(?<![\w:-])[0-9A-Fa-f]{2}([:-])(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}(?![\w-]|:\w)"
)
# Those of RFC 7042 for documentation, and made-up ones that no maker gives out.
MAC_ALLOWED = re.compile(r"00005e0053..|0200000000..|.{6}010203|0{12}|f{12}")

HOME = re.compile(r"(?:/home/|/Users/|[A-Za-z]:(?:\\{1,2}|/)Users(?:\\{1,2}|/))([\w.-]*\w)")
HOME_ALLOWED = set("root example somebody someone user username name you runner public".split())

KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----\s*(?:$|(?:\\n)?[A-Za-z0-9+/]{16})"  # not just the words
    r"|(?<![A-Za-z0-9])(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|glpat-[\w-]{16,}"
    r"|AKIA[0-9A-Z]{16}|xox[abprs]-[\w-]{10,}|sk-[\w-]{20,}"
    r"|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,})"
)
LOGIN = re.compile(r"://[^\s/:@\"']+:([^\s/@\"']+)@([\w.-]+)")
PASSWORD = re.compile(
    r"(?:passw(?:or)?d|passwort|passphrase|pwd|secret|token|api[_-]?key)[\"']?\s*(=|:)\s*"
    r"(?:\"([^\"\s]{4,})\"(?! [+*])|'([^'\s]{4,})'(?! [+*])"
    r"|([^\s\"'`,;&(){}\[\]<>|\\]{4,})(?=(\s*(?:#.*)?$)?))",
    re.IGNORECASE,
)
# Clearly made up, or the place where a real one goes.
MADE_UP = re.compile(
    r"example|hunter2|not-a-real|\*\*\*|\.\.\.|[${}<>%]"
    r"|zanzibar|brightlingsea|literal|of-the-user|tester@",  # in our own tests
    re.IGNORECASE,
)
NO_PASSWORD = set("true false none null optional required secret string bytes".split())

RUN = re.compile(r"[A-Za-z0-9]+")
PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
PHRASE_GAP = re.compile(r"[\s._/-]{0,2}")
LONGEST_PHRASE = 3
# A longer run is encoded data, not a name. Its pieces mean nothing.
LONGEST_NAME = 40

NICKNAME = "b" + "ox"
NICKNAMES = {
    f"{first}{NICKNAME}{end}"
    for first in ("", "settop", "sat", "tv", "test", "vu")
    for end in ("", "es")
}
# The nickname is also an ordinary word. It may stay next to one of these words,
# or, for the second pair, when it is glued to one of them in a single name.
NICKNAME_AFTER = set("bounding text dialog message list search combo black white border".split())
NICKNAME_BEFORE = set("plot plots sizing shadow drawing".split())
NICKNAME_GLUED_AFTER = set("check tick group spin dream tool sand h v".split())
NICKNAME_GLUED_BEFORE = set("info type branding".split())  # names in enigma2 itself


class CheckError(Exception):
    """The check could not do its work."""


def plain(text):
    """Return the text without accents."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char))


@functools.cache
def hash_word(word):
    return hashlib.sha256(f"dvb-testfarm:{word}".encode()).hexdigest()


def hash_line(kind, text):
    """Return the line for the word list for one word or short phrase."""
    text = plain(text).strip()
    words = RUN.findall(text)
    if not 1 <= len(words) <= LONGEST_PHRASE or re.search(r"[^A-Za-z0-9\s._-]", text):
        raise CheckError(f"give one to {LONGEST_PHRASE} words of plain letters and digits")
    return f"{kind} {hash_word(' '.join(words).lower())}"


def read_words(path):
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise CheckError(f"cannot read the word list: {error.strerror}") from None
    words = {}
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.startswith("#"):
            continue
        match = re.fullmatch(r"(\w+) ([0-9a-f]{64})", line.strip())
        if not match or match[1] not in REASONS:
            raise CheckError(f"line {number} of the word list is not a kind and a hash")
        words[match[2]] = match[1]
    if not words:
        raise CheckError("the word list is empty")
    return words


def address_allowed(text):
    numbers = [int(number) for number in text.split(".")]
    if max(numbers) > 255:
        return True  # not an address
    address = ipaddress.ip_address(bytes(numbers))
    return any(address in network for network in ALLOWED_NETWORKS)


def address6_allowed(text):
    try:
        address = ipaddress.IPv6Address(text)
    except ValueError:
        return True  # not an address, but a time or a service reference
    start = int(address) >> 112
    documentation = int(address) >> 96 == 0x20010DB8
    public = 0x2000 <= start <= 0x3FFF
    local = 0xFC00 <= start <= 0xFEFF
    return documentation or not (public or local)


def host_allowed(match):
    """Tell whether this is a name for documentation, or no name of a host at all."""
    labels = match[1].lower().rstrip(".").split(".")
    return labels[-1] == "example" or labels[0] in IN_CODE


def mac_allowed(text):
    return bool(MAC_ALLOWED.fullmatch(re.sub("[:-]", "", text).lower()))


def login_allowed(match):
    password, host = match[1], match[2]
    if MADE_UP.search(password) or ALLOWED_MAIL_DOMAIN.fullmatch(host.lower()):
        return True
    return bool(IPV4.fullmatch(host)) and address_allowed(host)


def password_allowed(match):
    """Tell whether this is code, or an example. In case of doubt it is not."""
    sign, value = match[1], match[2] or match[3]
    if value is not None:
        return bool(MADE_UP.search(value)) or value.isupper()  # the name of a secret
    value, alone = match[4], match[5] is not None
    if MADE_UP.search(value) or value.lower() in NO_PASSWORD:
        return True
    name = re.fullmatch(r"[A-Za-z_][\w.]*", value)
    if sign == "=":  # `token=token` in code; a real one nearly always has a digit
        return bool(name) and not re.search(r"\d", value)
    # `password: Secret` in code, and a sentence that goes on.
    return not alone or bool(re.fullmatch(r"[A-Z][A-Za-z]*", value) and value != value.upper())


def mail_allowed(text):
    domain = text.rpartition("@")[2].lower()
    return text == "noreply@github.com" or bool(ALLOWED_MAIL_DOMAIN.fullmatch(domain))


def nickname_allowed(parts, index):
    """Tell whether the nickname at this place is part of an ordinary term."""
    words = [word for word, _, _ in parts]
    run = parts[index][1]
    if words[max(0, index - 3) : index] == ["out", "of", "the"]:
        return True
    if index > 0:
        glued = parts[index - 1][1] == run
        if words[index - 1] in NICKNAME_AFTER or (
            glued and words[index - 1] in NICKNAME_GLUED_AFTER
        ):
            return True
    if index + 1 < len(parts):
        glued = parts[index + 1][1] == run
        if words[index + 1] in NICKNAME_BEFORE or (
            glued and words[index + 1] in NICKNAME_GLUED_BEFORE
        ):
            return True
    return False


class Checker:
    """Finds what is not allowed in a text, without saying what it was."""

    def __init__(self, words):
        self.words = words

    def reason(self, word):
        """Return why this word is refused, or None."""
        if word in NICKNAMES:
            return NICKNAME_REASON
        return REASONS.get(self.words.get(hash_word(word))) if self.words else None

    def word_reasons(self, line):
        line = plain(line)
        parts = []  # (word, number of its run, start, end)
        for number, run in enumerate(RUN.finditer(line)):
            text = run[0]
            pieces = list(PART.finditer(text)) if len(text) <= LONGEST_NAME else []
            if len(pieces) < 2:
                pieces = [re.match(".*", text)]
            elif reason := self.reason(text.lower()):
                yield reason
            for piece in pieces:
                word = piece[0].lower()
                span = (run.start() + piece.start(), run.start() + piece.end())
                parts.append((word, number, span))

        for index, (word, _, (start, end)) in enumerate(parts):
            whole = word == line[start:end].lower() and not (
                line[start - 1 : start].isalnum() or line[end : end + 1].isalnum()
            )
            # Two letters inside a longer name, or after an apostrophe as in
            # French, are not a word of their own.
            counts = len(word) > 2 or (whole and line[start - 1 : start] not in ("'", "\u2019"))
            reason = self.reason(word) if counts else None
            if reason and not (reason == NICKNAME_REASON and nickname_allowed(parts, index)):
                yield reason

            phrase = word
            for following in range(index + 1, min(index + LONGEST_PHRASE, len(parts))):
                gap = line[parts[following - 1][2][1] : parts[following][2][0]]
                if not PHRASE_GAP.fullmatch(gap):
                    break
                phrase += " " + parts[following][0]
                if reason := self.reason(phrase):
                    yield reason

    def reasons(self, line):
        """Return why this line is refused; an empty list when it is fine."""
        return sorted({*self.word_reasons(line), *self.form_reasons(line)})

    def form_reasons(self, line):
        """Return what is refused for its form, whatever the words are."""
        found = set()
        addresses = (match[0] for match in IPV4.finditer(line))
        addresses6 = (match[0] for match in IPV6.finditer(line))
        if (
            IPV4_START.search(line)
            or not all(map(address_allowed, addresses))
            or not all(map(address6_allowed, addresses6))
        ):
            found.add("a network address")
        if not all(mail_allowed(match[0]) for match in MAIL.finditer(line)):
            found.add("an e-mail address")
        if not all(mac_allowed(match[0]) for match in MAC.finditer(line)):
            found.add("the hardware address of a device")
        if not all(map(host_allowed, HOST.finditer(line))):
            found.add("the name of a host")
        if any(match[1].lower() not in HOME_ALLOWED for match in HOME.finditer(line)):
            found.add("the home folder of a person")
        if KEY.search(line) or not all(map(login_allowed, LOGIN.finditer(line))):
            found.add("a key or a login")
        if not all(map(password_allowed, PASSWORD.finditer(line))):
            found.add("a password")
        return found

    def text_reasons(self, text):
        for number, line in enumerate(re.split(r"\r\n|\r|\n", text), 1):
            for reason in self.reasons(line):
                yield number, reason


def git(*arguments, stdin=None):
    command = ["git", "--no-replace-objects", "-c", "log.showSignature=false", *arguments]
    result = subprocess.run(command, input=stdin, capture_output=True)
    if result.returncode:
        raise CheckError(f"git {arguments[0]} failed")
    return result.stdout


def git_text(*arguments):
    return git(*arguments).decode("utf-8", "replace")


def decode(data):
    """Return the text in a file, or None for a binary file."""
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return data.decode("utf-32", "replace")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", "replace")
    if b"\0" in data:
        # Two bytes for a letter, without the mark that says so.
        for start, name in ((1, "utf-16-le"), (0, "utf-16-be")):
            if data[start::2].count(0) > len(data) * 0.4:
                return data.decode(name, "replace")
        # A log can have some of them, for example after a power cut.
        if not looks_like_text(data.replace(b"\0", b"")):
            return None
        data = data.replace(b"\0", b" ")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


CONTROL = bytes(set(range(32)) - set(b"\t\n\r\f\x1b"))


def looks_like_text(data):
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return bool(data) and len(data.translate(None, CONTROL)) == len(data)


PRINTABLE = re.compile(rb"[\x20-\x7e]{8,}")


class Report:
    """Collects matches, and names files only when the name itself is fine."""

    def __init__(self, checker):
        self.checker = checker
        self.lines = []
        self.binary = set()

    def add(self, place, reason):
        self.lines.append(f"{place}: {reason}")

    def text(self, place, text):
        for number, reason in self.checker.text_reasons(text):
            self.add(f"{place}, line {number}", reason)

    def path_label(self, path):
        if self.checker.reasons(path):
            return "(name withheld)"
        return path if path.isprintable() else ascii(path)

    def path(self, prefix, path):
        for reason in self.checker.reasons(path):
            self.add(f"{prefix}a file name", reason)

    def file(self, prefix, path, data):
        text = decode(data)
        if text is None:
            self.binary.add(path)
            # Only what has a form of its own: any three letters are a word by chance.
            pieces = (piece[0].decode() for piece in PRINTABLE.finditer(data))
            for reason in sorted(
                {one for piece in pieces for one in self.checker.form_reasons(piece)}
            ):
                self.add(f"{prefix}{self.path_label(path)}", reason)
            return
        for number, reason in self.checker.text_reasons(text):
            self.add(f"{prefix}{self.path_label(path)}:{number}", reason)


def check_files(report, root):
    names = git_text(
        "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"
    )
    count = 0
    for name in sorted(set(names.split("\0")) - {""}):
        path = root / name
        if path.is_symlink():
            data = str(path.readlink()).encode()
        elif path.is_file():
            data = path.read_bytes()
        else:
            continue  # deleted but not committed yet, or a submodule
        count += 1
        report.path("", name)
        report.file("", name, data)
    return count


REVISIONS = ("--branches", "--tags", "--remotes", "--glob=refs/notes", "--glob=refs/pull", "HEAD")


def check_commits(report):
    fields = git_text("log", "-z", "--format=%H%x00%an%x00%ae%x00%cn%x00%ce%x00%B", *REVISIONS)
    fields = fields.split("\0")
    count = 0
    for start in range(0, len(fields) - 5, 6):
        commit, author, author_mail, committer, committer_mail, message = fields[start : start + 6]
        place = f"commit {commit[:12]}"
        check_person(report, f"{place}: author", author, author_mail)
        check_person(report, f"{place}: committer", committer, committer_mail)
        report.text(f"{place}: message", message)
        count += 1
    return count


def check_person(report, place, name, mail):
    reasons = set(report.checker.reasons(name)) | set(report.checker.reasons(mail))
    if not mail_allowed(mail):  # also refuses user@computer, which git makes up itself
        reasons.add("an e-mail address")
    for reason in sorted(reasons):
        report.add(place, reason)


def check_old_files(report):
    """Check every version of every file, and every name a file ever had."""
    output = git(
        *("log", "-z", "--reverse", "--format=%x01%H", "--raw", "--no-abbrev"),
        *("--no-renames", "--diff-merges=separate", "--root", *REVISIONS),
    ).decode("utf-8", "replace")
    fields = iter(output.split("\0"))
    commit, blobs, paths = "", {}, set()
    for field in fields:
        field = field.lstrip("\n")
        if field.startswith("\x01"):
            commit = field[1:13]
        elif field.startswith(":"):
            _, mode, _, blob, _ = field.split(" ")
            path = next(fields)
            if path not in paths:
                paths.add(path)
                report.path(f"commit {commit}: ", path)
            if mode not in ("000000", "160000"):  # deleted, or a submodule
                blobs.setdefault(blob, (commit, path))

    data = git("cat-file", "--batch", stdin="".join(f"{blob}\n" for blob in blobs).encode())
    position = 0
    for commit, path in blobs.values():
        end = data.index(b"\n", position)
        size = int(data[position:end].split()[2])
        position = end + 1 + size + 1
        report.file(f"commit {commit}: ", path, data[end + 1 : end + 1 + size])


def check_refs(report):
    names = git_text(
        "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes", "refs/tags"
    )
    for name in names.splitlines():
        for reason in report.checker.reasons(name):
            report.add("the name of a branch or tag", reason)

    form = (
        "%(objecttype)%00%(objectname:short)%00%(taggername)%00%(taggeremail:trim)%00%(contents)%00"
    )
    fields = git_text("for-each-ref", f"--format={form}", "refs/tags").split("\0")
    for start in range(0, len(fields) - 5, 5):
        kind, tag, name, mail, message = fields[start : start + 5]
        if kind.strip() == "tag":
            check_person(report, f"tag {tag}: tagger", name, mail)
            report.text(f"tag {tag}: message", message)


def check(words_path=None):
    words = {} if words_path is None else read_words(words_path)
    report = Report(Checker(words))
    root = Path(git_text("rev-parse", "--show-toplevel").rstrip("\n"))
    if git_text("rev-parse", "--is-shallow-repository").strip() != "false":
        raise CheckError("this clone is shallow; the check needs the whole history")

    files = check_files(report, root)
    commits = check_commits(report)
    check_old_files(report)
    check_refs(report)

    for line in report.lines:
        print(line)
    if report.binary:
        names = ", ".join(sorted(map(report.path_label, report.binary)))
        print(f"note: look at these yourself, they are not text: {names}")
    if not words:
        print("note: no list of your own words, so names of people and places are not looked for")
    summary = f"{len(report.lines)} found" if report.lines else "nothing found"
    print(f"privacy check: {summary} ({files} files, {commits} commits with every old version)")
    return 1 if report.lines else 0


def main():
    parser = argparse.ArgumentParser(description="Refuse private data in files and history.")
    parser.add_argument(
        "--words",
        type=Path,
        default=os.environ.get("DVB_TESTFARM_WORDS") or None,
        metavar="FILE",
        help="your own refused words, as hashes; the default is the file that"
        " DVB_TESTFARM_WORDS names. Keep it outside this repository",
    )
    parser.add_argument(
        "--hash",
        choices=REASONS,
        metavar="KIND",
        help=f"print a line for the word list; KIND is {', '.join(REASONS)}",
    )
    options = parser.parse_args()
    try:
        if options.hash:
            print(hash_line(options.hash, sys.stdin.read()))
            return 0
        return check(options.words)
    except CheckError as error:
        print(f"privacy check: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
