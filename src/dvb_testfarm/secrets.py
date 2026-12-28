# SPDX-License-Identifier: GPL-2.0-or-later
"""Secrets: found by name outside git, and hidden in all output."""

import base64
import contextlib
import json
import logging
import re
from pathlib import Path
from urllib.parse import quote, quote_plus

import pytest

MASK = "***"
NAME = re.compile(r"[A-Z][A-Z0-9_]*")
SHORTEST = 4
CUT = re.compile(r"(\.{3,}|\u2026)")
SHORTEST_PIECE = 3


class SecretError(pytest.UsageError):
    """A secret cannot be used. The message never holds the value."""


class Secret:
    """A value that does not show itself. Only `reveal` returns it."""

    __slots__ = ("name", "_value")

    def __init__(self, name, value=None):
        self.name = name
        self._value = value

    @property
    def found(self):
        return self._value is not None

    def reveal(self):
        if self._value is None:
            raise SecretError(f"the secret {self.name} has no value")
        return self._value

    def __repr__(self):
        return f"Secret({MASK})"

    __str__ = __repr__

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    def __reduce__(self):
        raise TypeError("a secret cannot be written to a file")


class SecretStore:
    """The values: first from the environment, then from the file."""

    def __init__(self, environment, from_file=None):
        self._sources = (environment, from_file or {})

    def get(self, name):
        for source in self._sources:
            if source.get(name):
                return source[name]
        return None


def read_secrets(path, environment):
    """Read a file with NAME=value lines; `path` may be None."""
    if path is None:
        return SecretStore(environment)
    path = Path(path).expanduser().resolve()
    if any((parent / ".git").exists() for parent in path.parents):
        raise SecretError(f"{path}: this file is inside a git repository; keep it elsewhere")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        reason = getattr(error, "strerror", None) or "not UTF-8 text"
        raise SecretError(f"cannot read the secrets in {path}: {reason}") from None
    values = {}
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.startswith("#"):
            continue
        name, equals, value = line.partition("=")
        if not equals or not NAME.fullmatch(name):
            raise SecretError(f"{path}, line {number}: write NAME=value, the name in capitals")
        values[name] = value
    return SecretStore(environment, values)


def spellings(value):
    """Yield the forms in which a text turns up in reprs, addresses and headers."""
    yield value
    for base in (value, ascii(value)[1:-1], repr(value.encode())[2:-1], json.dumps(value)[1:-1]):
        yield base
        yield base.replace("\\'", "'")
        yield base.replace('\\"', '"')
    escaped = value.replace("\\", "\\\\")
    yield from (escaped, escaped.replace("'", "\\'"), escaped.replace('"', '\\"'))
    yield from (quote(value), quote(value, safe=""), quote_plus(value))
    for encode in (base64.b64encode, base64.urlsafe_b64encode):
        yield encode(value.encode()).decode()


class Hidden:
    """Texts that may not appear in output."""

    def __init__(self):
        self._texts = []
        self._pins = {}  # {pin: where it is in a text}

    @property
    def active(self):
        return bool(self._texts or self._pins)

    def add_pin(self, value):
        """Hide a short number, but only where it stands on its own.

        The same digits are in many longer numbers, such as a time or a frequency.
        """
        end, start = value[:SHORTEST_PIECE], value[-SHORTEST_PIECE:]  # when it was shortened
        self._pins[value] = re.compile(
            rf"(?<![0-9]){value}(?![0-9])"
            rf"|(?<![0-9]){end}(?=\.{{3}}|\u2026)"
            rf"|(?:(?<=\.{{3}})|(?<=\u2026)){start}(?![0-9])"
        )

    def holds(self, text):
        """Tell whether a secret is in this text. A pin does not count: any list can hold it."""
        return self._clean_texts(text) != text

    def add(self, value):
        """Hide this text from now on, in all its usual spellings."""
        if len(value) < SHORTEST:
            raise SecretError(
                f"a secret is shorter than {SHORTEST} characters; it cannot be hidden"
            )
        texts = set(self._texts) | set(spellings(value))
        for line in value.splitlines():  # a key shows up line by line
            if len(line.strip()) >= SHORTEST:
                texts.update(spellings(line.strip()))
        self._texts = sorted(texts, key=len, reverse=True)

    def clean(self, text):
        """Return the text with every hidden text replaced."""
        text = self._clean_texts(text)
        for pin in self._pins.values():
            text = pin.sub(MASK, text)
        return text

    def _clean_texts(self, text):
        for hidden in self._texts:
            text = text.replace(hidden, MASK)
        if self._texts and CUT.search(text):
            pieces = CUT.split(text)  # text and dots, in turn
            for index in range(0, len(pieces), 2):
                if index:
                    pieces[index] = self._clean_start(pieces[index])
                if index < len(pieces) - 1:
                    pieces[index] = self._clean_end(pieces[index])
            text = "".join(pieces)
        return text

    def _clean_start(self, text):
        """Hide the last part of a secret, left over when pytest shortened a text."""
        for hidden in self._texts:
            for size in range(len(hidden) - 1, SHORTEST_PIECE - 1, -1):
                if text.startswith(hidden[-size:]):
                    return MASK + text[size:]
        return text

    def _clean_end(self, text):
        for hidden in self._texts:
            for size in range(len(hidden) - 1, SHORTEST_PIECE - 1, -1):
                if text.endswith(hidden[:size]):
                    return text[:-size] + MASK
        return text

    def clean_all(self, value, _seen=None):
        """Clean the texts in a value from pytest: a report, a list, a traceback."""
        seen = set() if _seen is None else _seen
        if not self.active or id(value) in seen:
            return value
        if isinstance(value, str):
            return self.clean(value)
        if type(value) in (list, tuple):
            return type(value)(self.clean_all(part, seen) for part in value)
        if type(value) is dict:
            return {key: self.clean_all(part, seen) for key, part in value.items()}
        if type(value).__module__.startswith("_pytest."):
            seen.add(id(value))
            for name, part in list(getattr(value, "__dict__", {}).items()):
                object.__setattr__(value, name, self.clean_all(part, seen))
        return value

    @contextlib.contextmanager
    def in_logs(self):
        """Clean every log record as soon as it is made."""
        make = logging.getLogRecordFactory()

        def make_clean(*args, **kwargs):
            record = make(*args, **kwargs)
            if not self.active:
                return record
            with contextlib.suppress(Exception):  # logging itself reports a bad format
                message = record.getMessage()
                if self.clean(message) != message:
                    record.msg, record.args = self.clean(message), ()
            if record.exc_info and record.exc_info[0]:
                record.exc_text = self.clean(logging.Formatter().formatException(record.exc_info))
            return record

        logging.setLogRecordFactory(make_clean)
        try:
            yield
        finally:
            logging.setLogRecordFactory(make)


class CleanStream:
    """Stands in for sys.stdout or sys.stderr and cleans what is written."""

    def __init__(self, stream, hidden):
        self.stream = stream
        self._hidden = hidden

    def write(self, text):
        self.stream.write(self._hidden.clean(text))
        return len(text)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def __getattr__(self, name):
        return getattr(self.stream, name)


HIDDEN = Hidden()


def hide(value):
    """Hide a text that was made from a secret, such as a session key."""
    HIDDEN.add(value)
