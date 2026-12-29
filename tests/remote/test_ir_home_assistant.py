# SPDX-License-Identifier: GPL-2.0-or-later
"""The signal of a key, and how it goes to a transmitter with ESPHome."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from dvb_testfarm.compat.models import read_models
from dvb_testfarm.modules import ir_codes, ir_inside
from dvb_testfarm.modules.ir import MuteRefused
from dvb_testfarm.modules.ir_codes import CodesError, codes_of, nec_bytes, nec_signal, read_codes
from dvb_testfarm.modules.ir_home_assistant import HomeAssistantTransmitter
from dvb_testfarm.outcome import NoResult
from dvb_testfarm.secrets import Secret

ROOT = Path(__file__).resolve().parents[2]
TOKEN = Secret("IR_TOKEN", "hunter2token")
ACTION = "esphome.example_send_raw"
FILE = """
[[protocols]]
name = "example"
protocol = "nec"
variant = "{}"
[protocols.scancodes]
{} = "KEY_OK"
0x0102 = "KEY_MUTE"
"""


def decode(signal):
    """The bytes of a signal, as a receiver reads them."""
    assert signal[:2] == [9000, -4500]
    bits = [-off > 1000 for off in signal[3:67:2]]
    return bytes(sum(bits[at + n] << n for n in range(8)) for at in range(0, 32, 8))


@pytest.mark.parametrize(
    ("variant", "scancode", "wire"),
    [
        ("nec", 0x071A, "07f81ae5"),
        ("nec-x", 0x80102F, "80102fd0"),
        ("nec-32", 0x12345678, "34127856"),
    ],
)
def test_the_bytes_are_those_of_linux(variant, scancode, wire):
    data = nec_bytes(scancode, variant)
    assert data.hex() == wire
    assert decode(nec_signal(data)) == data


def test_holding_a_key_repeats_without_the_code():
    short, long = nec_signal(b"\x07\xf8\x1a\xe5"), nec_signal(b"\x07\xf8\x1a\xe5", 1)
    assert long[: len(short)] == short
    again = long[len(short) :]
    assert len(again) == 9 * 4 and again[1:4] == [9000, -2250, 560]
    starts = [sum(map(abs, long[: at + 1])) for at in range(len(short), len(long), 4)]
    assert starts == [108000 * number for number in range(1, 10)]


def test_the_format_is_that_of_linux(tmp_path):
    path = tmp_path / "example.toml"
    path.write_text(FILE.format("nec", "0x071a"))
    assert read_codes(path) == {"KEY_OK": ("nec", 0x071A)}


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (FILE.format("nec", "0x1071a"), "no scancode of nec"),
        (FILE.format("sony-12", "0x071a"), "not known here"),
        ("", "has no keys"),
        ("[", "cannot be read"),
    ],
)
def test_a_file_that_is_wrong(tmp_path, text, why):
    path = tmp_path / "example.toml"
    path.write_text(text)
    with pytest.raises(CodesError, match=why):
        read_codes(path)


def test_every_remote_control_can_be_sent_and_none_has_mute():
    for path in ir_codes.remotes_folder().glob("*.toml"):
        assert "MUTE" not in path.read_text(encoding="utf-8")
        assert read_codes(path)


def test_the_sf8008_has_a_code_for_every_key_but_mute():
    facts = read_models()["sf8008"].facts
    missing = set(facts["remote.keys"]) - set(codes_of(facts["remote"]))
    assert missing <= {"KEY_MUTE", "KEY_TV2"}  # the driver has no code for the second


def test_the_remotes_are_installed_without_a_clone():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"share/dvb-testfarm/remotes" = ["remotes/*.toml"]' in text


# What the receiver tells


def test_the_table_of_a_driver_becomes_such_a_file(tmp_path):
    # As the SF8008 has them: all four bytes, two remote controls, and one that is no NEC.
    found = [(0x07F81AE5, 352), (0x07F819E6, 113), (0x05FA07F8, 352), (0xFFFFFFFF, 107)]
    text = ir_inside.as_text(found, {352: "KEY_OK", 113: "KEY_MUTE", 107: "KEY_END"})
    assert "MUTE" not in text and "KEY_END" not in text and text.count("[[protocols]]") == 2
    (tmp_path / "x.toml").write_text(text)
    assert read_codes(tmp_path / "x.toml") == {"KEY_OK": ("nec", 0x071A)}


# Home Assistant


@pytest.fixture
def home():
    """A Home Assistant that writes down what it is asked."""

    class Handler(BaseHTTPRequestHandler):
        def answer(self):
            data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            server.asked.append(
                (self.path, self.headers["Authorization"], data and json.loads(data))
            )
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"state": server.state}).encode())

        do_GET = do_POST = answer

        def log_message(self, *arguments):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.asked, server.state = [], "on"
    server.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def test_a_key_goes_to_the_action(home):
    HomeAssistantTransmitter(home.url, ACTION, TOKEN).press("ok", "octagon4")
    ((path, login, data),) = home.asked
    assert path == "/api/services/esphome/example_send_raw" and login == "Bearer hunter2token"
    assert decode(data["code"]).hex() == "07f81ae5"
    assert (data["carrier_hz"], data["repeat"]) == (38000, 1)


def test_mute_does_not_go_out(home):
    transmitter = HomeAssistantTransmitter(home.url, ACTION, TOKEN, codes={"KEY_MUTE": ("nec", 1)})
    with pytest.raises(MuteRefused):
        transmitter.press("mute")
    assert home.asked == []


def test_a_transmitter_that_is_gone(home):
    transmitter = HomeAssistantTransmitter(home.url, ACTION, TOKEN, online="binary_sensor.ir")
    transmitter.open()
    home.state = "unavailable"
    with pytest.raises(NoResult, match="not connected"):
        transmitter.open()


@pytest.mark.parametrize(("key", "remote"), [("ok", "unknown"), ("ok", None), ("f12", "octagon4")])
def test_a_signal_that_nobody_knows(home, key, remote):
    with pytest.raises(NoResult):
        HomeAssistantTransmitter(home.url, ACTION, TOKEN).press(key, remote)
    assert home.asked == []


@pytest.mark.parametrize("seconds", [-1, 16])
def test_no_key_is_held_too_long(home, seconds):
    with pytest.raises(ValueError, match="hold a key"):
        HomeAssistantTransmitter(home.url, ACTION, TOKEN).press("ok", "octagon4", seconds)


@pytest.mark.parametrize("action", ["light.turn_on", "esphome.a/b", "esphome"])
def test_only_an_action_of_esphome(action):
    with pytest.raises(ValueError, match="ESPHome"):
        HomeAssistantTransmitter("https://example.com", action, TOKEN)


def test_wake_presses_power_once(home):
    answers = iter([False, False, True])
    HomeAssistantTransmitter(home.url, ACTION, TOKEN).wake(lambda: next(answers), "octagon4", 5)
    ((_, _, data),) = home.asked
    assert decode(data["code"]).hex() == "07f859a6"


def test_a_receiver_that_is_on_is_not_switched(home):
    assert HomeAssistantTransmitter(home.url, ACTION, TOKEN).wake(lambda: True, "octagon4") == 0
    assert home.asked == []


def test_a_receiver_that_does_not_wake(home):
    with pytest.raises(TimeoutError, match="KEY_POWER"):
        HomeAssistantTransmitter(home.url, ACTION, TOKEN).wake(lambda: False, "octagon4", 0.1)
