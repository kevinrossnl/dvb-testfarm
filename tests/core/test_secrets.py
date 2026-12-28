# SPDX-License-Identifier: GPL-2.0-or-later
"""Secrets come from outside the file, and never show up again."""

import base64
import copy
import json
import logging
import pickle
import subprocess
from random import choices
from string import ascii_letters
from urllib.parse import quote

import pytest
from fake_place import FakePlace

from dvb_testfarm.config import ConfigError, load_config, parse_config
from dvb_testfarm.places.base import build_places
from dvb_testfarm.secrets import Hidden, Secret, SecretError, SecretStore, read_secrets


@pytest.fixture
def value():
    """A new fake secret for every test, with characters that are often escaped."""
    return "".join(choices(ascii_letters, k=12)) + "'\\&é " + "".join(choices(ascii_letters, k=6))


@pytest.mark.parametrize(
    "field",
    [
        "settings: {{password: {0}}}",
        "settings: {{root_password: {0}}}",
        "settings: {{apikey: {0}}}",
        "settings: {{pin: 4{1}}}",
        "settings: {{password: [{0}]}}",
        "settings: {{password: {{{0}: x}}}}",
        "settings: {{password: {{secret: {0}}}}}",
        "settings: {{password: {{secret: NAME, value: {0}}}}}",
        "settings: {{url: 'http://root:{0}@192.0.2.10/'}}",
        "address: root:{0}@192.0.2.10",
        "properties: {{oscam.password: {0}}}",
        "password: {0}",
        "model: [{0}]",
        "labels: {0}",
        "role: {0}",
        "impact: {0}",
        "forbidden: [Bad {0}]",
        "windows: [{{from: {0}, to: '06:00', timezone: UTC}}]",
        "windows: [{{from: '05:00', to: '06:00', timezone: {0}}}]",
        "properties: {{Bad {0}: 1}}",
        "password {0}",
        "password: {0}: x",
        "password: '{0}",
    ],
)
def test_error_does_not_show_a_literal_secret(tmp_path, field):
    fake = "".join(choices("abcdefgh", k=12))
    digits = "".join(choices("123456789", k=11))
    path = tmp_path / "devices.yaml"
    path.write_text(f"devices:\n  tv:\n    kind: receiver\n    {field.format(fake, digits)}\n")

    with pytest.raises(ConfigError) as caught:
        load_config(path)

    assert fake not in str(caught.value)
    assert digits not in str(caught.value)
    # Nothing to show in "during handling of the above exception" either.
    assert caught.value.__context__ is None or caught.value.__suppress_context__


def test_error_for_a_literal_secret_says_what_to_do():
    with pytest.raises(ConfigError) as caught:
        parse_config({"devices": {"tv": {"kind": "pc", "settings": {"password": "x" * 9}}}})

    assert "devices.tv.settings.password: looks like a secret" in str(caught.value)
    assert "{secret: NAME}" in str(caught.value)


def test_not_everything_is_a_secret():
    settings = {"key_file": "/home/example/.ssh/id", "monkey": "yes", "use_password": False}
    config = parse_config({"devices": {"tv": {"kind": "pc", "settings": settings}}})

    assert config.devices[0].settings == settings


def place_with(store, settings):
    config = parse_config({"devices": {"desk": {"kind": "pc", "settings": settings}}})
    (place,) = build_places(config, {"pc": FakePlace}, store)
    return place


def test_value_comes_from_the_store(value):
    place = place_with(SecretStore({"TV_PASSWORD": value}), {"password": {"secret": "TV_PASSWORD"}})

    secret = place.device.settings["password"]
    assert secret.reveal() == value
    assert value not in f"{secret} {secret!r} {place!r} {place.device!r} {vars(place)}"
    assert not place.missing


def test_missing_value_does_not_stop_the_others():
    place = place_with(SecretStore({}), {"password": {"secret": "TV_PASSWORD"}})

    assert place.missing == ["settings.password"]
    with pytest.raises(SecretError, match="has no value"):
        place.device.settings["password"].reveal()


def test_place_that_wants_a_secret_refuses_text():
    class Odd(FakePlace):
        settings = {"greeting": Secret}

    config = parse_config({"devices": {"a": {"kind": "pc", "settings": {"greeting": "hello"}}}})

    with pytest.raises(ConfigError) as caught:
        build_places(config, {"pc": Odd}, SecretStore({}))
    assert "devices.a.settings.greeting: is a secret" in str(caught.value)
    assert "hello" not in str(caught.value)


def test_secret_cannot_be_copied_out(value):
    secret = Secret("NAME", value)

    with pytest.raises(TypeError):
        pickle.dumps(secret)
    assert copy.deepcopy(secret) is secret
    assert not hasattr(secret, "__dict__")


# The file with secrets


def test_file_and_environment(tmp_path, value):
    path = tmp_path / "secrets"
    path.write_text(f"# comment\n\nONE={value}\nTWO=a=b=c\n", encoding="utf-8")

    store = read_secrets(path, {"TWO": "from the environment", "THREE": "3333"})

    assert store.get("ONE") == value
    assert store.get("TWO") == "from the environment"
    assert store.get("THREE") == "3333"
    assert store.get("FOUR") is None
    assert value not in repr(store)


@pytest.mark.parametrize("line", ["{0}", "one={0}", "{0} = x"])
def test_error_in_the_file_shows_no_value(tmp_path, line):
    fake = "".join(choices("abcdefgh", k=12))
    path = tmp_path / "secrets"
    path.write_text(f"ONE=1234\n{line.format(fake)}\n")

    with pytest.raises(SecretError, match="line 2") as caught:
        read_secrets(path, {})
    assert fake not in str(caught.value)


def test_file_inside_git_is_refused(tmp_path):
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    (tmp_path / "sub").mkdir()
    path = tmp_path / "sub/secrets"
    path.write_text("ONE=1234\n")

    with pytest.raises(SecretError, match="inside a git repository"):
        read_secrets(path, {})


def test_file_that_is_not_there(tmp_path):
    with pytest.raises(SecretError, match="cannot read"):
        read_secrets(tmp_path / "nothing", {})


# Hiding


@pytest.fixture
def hidden(value):
    hidden = Hidden()
    hidden.add(value)
    return hidden


@pytest.mark.parametrize(
    "spell",
    [
        str,
        repr,
        ascii,
        json.dumps,
        quote,
        lambda text: repr(text.encode()),
        lambda text: base64.b64encode(text.encode()).decode(),
    ],
    ids=["plain", "repr", "ascii", "json", "url", "bytes", "base64"],
)
def test_other_spellings_are_hidden(hidden, value, spell):
    text = hidden.clean(f"before {spell(value)} after")

    assert text.startswith("before ") and text.endswith(" after")
    assert "***" in text
    assert value[:8] not in text and value[-6:] not in text
    assert base64.b64encode(value.encode()).decode()[:8] not in text


def test_abbreviated_text_is_hidden(hidden, value):
    for cut in range(3, len(value)):
        text = hidden.clean(f"x = '{value[:cut]}...{value[-cut:]}'")
        assert value[:3] not in text, cut
        assert value[-3:] not in text, cut
    assert hidden.clean("nothing... special") == "nothing... special"


def test_every_line_of_a_key_is_hidden():
    lines = ["".join(choices(ascii_letters, k=40)) for _ in range(3)]
    hidden = Hidden()
    hidden.add("-----BEGIN KEY-----\n" + "\n".join(lines) + "\n-----END KEY-----\n")

    text = hidden.clean(f"E   {lines[1]}")

    assert text == "E   ***"


def test_short_secret_is_refused():
    with pytest.raises(SecretError, match="shorter than 4"):
        Hidden().add("abc")


def test_longest_secret_first():
    hidden = Hidden()
    hidden.add("abcd")
    hidden.add("abcdefgh")

    assert hidden.clean("abcdefgh") == "***"


@pytest.mark.parametrize(
    "text",
    ["pin={}", "'{}'", "[True, {}, 1]", "a\\n{}\\n", "pin{}x", "{}", "{}{}", "servicepin.0={}..."],
)
def test_a_pin_is_hidden(text):
    hidden = Hidden()
    hidden.add_pin("8264")
    assert hidden.active
    whole = text.replace("{}{}", "{} {}").replace("{}", "8264")
    assert "8264" not in hidden.clean(whole)
    assert "***" in hidden.clean(whole)


def test_a_pin_that_was_cut_is_hidden():
    hidden = Hidden()
    hidden.add_pin("8264")
    assert hidden.clean("x 826...264 y") == "x ***...*** y"
    assert hidden.clean("x 826\u2026264 y") == "x ***\u2026*** y"


def test_a_pin_is_not_the_digits_of_a_longer_number():
    hidden = Hidden()
    hidden.add_pin("8264")
    for text in ("started 1798382640", "frequency 11826400", "18264", "82641", "826 264"):
        assert hidden.clean(text) == text


def test_a_pin_is_no_reason_to_refuse_a_file():
    """Any list of channels can hold these digits. A real secret is another matter."""
    hidden = Hidden()
    hidden.add_pin("8264")
    hidden.add("swordfish")
    assert not hidden.holds("8264:00c00000:0001")
    assert hidden.holds("a swordfish")


def test_log_records_are_cleaned(hidden, value, caplog):
    logger = logging.getLogger("test_secrets")
    with hidden.in_logs():
        logger.warning("logging in with %s", value)
        logger.warning("%d tuners", 2)
        try:
            raise OSError(value)
        except OSError:
            logger.exception("failed")

    assert value not in caplog.text
    assert "logging in with ***" in caplog.text
    assert "2 tuners" in caplog.text
    assert "OSError: ***" in caplog.text
    assert caplog.records[1].args == (2,)
