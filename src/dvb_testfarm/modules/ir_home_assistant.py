# SPDX-License-Identifier: GPL-2.0-or-later
"""An infrared transmitter with ESPHome, through Home Assistant. docs/remote.md explains it.

@pytest.fixture(scope="session")
def ir_transmitter():
    return HomeAssistantTransmitter(url, "esphome.my_transmitter_send_raw", token)
"""

import re
import time

from ..connect.home_assistant import HomeAssistantServer
from ..outcome import NoResult, Reason
from ..wait import wait_until
from .ir import Transmitter
from .ir_codes import CARRIER, CodesError, codes_of, signal_of

ACTION = re.compile(r"esphome\.[a-z0-9_]+")
SENSOR = re.compile(r"binary_sensor\.[a-z0-9_]+")
LONGEST = 15  # seconds; more is a mistake, and keeps the transmitter busy


class HomeAssistantTransmitter(Transmitter):
    """Sends the signal of a key with an action of ESPHome that takes a raw signal.

    url      such as https://home-assistant.example.com:8123
    action   such as esphome.my_transmitter_send_raw
    token    a Secret with an access token
    online   what says that the transmitter is there, such as binary_sensor.my_transmitter_status
    codes    {key: (variant, scancode)}; without it those of the folder `remotes`
    """

    def __init__(self, url, action, token, online=None, codes=None):
        if not ACTION.fullmatch(action):
            raise ValueError(f"not an action of ESPHome: {action!r}")
        if online is not None and not SENSOR.fullmatch(online):
            raise ValueError(f"must start with `binary_sensor.`: {online!r}")
        self._server = HomeAssistantServer(url, token)
        self._action, self._online, self._codes = action, online, codes

    def __repr__(self):
        return "<HomeAssistantTransmitter>"

    def open(self):
        # Home Assistant also says yes when the transmitter is gone, so ask first.
        if self._online and self._server.ask(f"states/{self._online}").get("state") != "on":
            raise NoResult(Reason.CONNECTION, "the infrared transmitter is not connected")

    def wake(self, answers, remote, timeout=120):
        """Press KEY_POWER once, for a receiver in deep standby. Return the seconds it took.

        `answers` is a function that says whether the receiver answers. One that answers gets
        no key, because KEY_POWER would switch it to standby.
        """
        if answers():
            return 0
        self.open()
        start = time.monotonic()
        self.press("KEY_POWER", remote)
        wait_until(answers, timeout, "the receiver after KEY_POWER", interval=1)
        return time.monotonic() - start

    def transmit(self, key, remote, seconds):
        if not 0 <= seconds <= LONGEST:
            raise ValueError(f"hold a key for 0 to {LONGEST} seconds, not {seconds}")
        try:
            codes = self._codes or codes_of(remote)
            signal = signal_of(codes, key, seconds)
        except CodesError as error:
            raise NoResult(Reason.ERROR, str(error)) from None
        path = "services/" + self._action.replace(".", "/")
        self._server.ask(path, {"code": signal, "carrier_hz": CARRIER, "repeat": 1})
        # The answer comes before the signal ends.
        time.sleep(sum(map(abs, signal)) / 1_000_000)
