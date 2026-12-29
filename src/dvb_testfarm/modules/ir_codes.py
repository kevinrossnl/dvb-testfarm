# SPDX-License-Identifier: GPL-2.0-or-later
"""How the keys of a remote control look as a signal. docs/remote.md explains it.

The codes are in the folder `remotes`, one file for every remote control, in the format that
Linux has for this: `man 5 rc_keymap`. So a file of ir-keytable works here, and ours there.
"""

import sysconfig
import tomllib
from pathlib import Path

from .ir import MUTE, key_name

CARRIER = 38000  # hertz
# NEC, in microseconds: https://www.sbprojects.net/knowledge/ir/nec.php
START, REPEAT, SHORT, LONG = (9000, 4500), (9000, 2250), 560, 1690
PERIOD = 108000  # from the start of a signal to that of the next, as long as a key is down
VARIANTS = ("nec", "nec-x", "nec-32")


class CodesError(ValueError):
    """The file of a remote control is not right, or its protocol is not known here."""


def remotes_folder():
    """Return the folder: in a clone, or where pip put it."""
    clone = Path(__file__).resolve().parents[3] / "remotes"
    if clone.is_dir():
        return clone
    return Path(sysconfig.get_path("data")) / "share/dvb-testfarm/remotes"


def nec_bytes(scancode, variant):
    """Return the four bytes of a signal, as Linux describes them in `rc-protos`."""
    size = {"nec": 2, "nec-x": 3, "nec-32": 4}[variant]
    if not 0 <= scancode < 1 << (8 * size):
        raise CodesError(f"{scancode:#x} is no scancode of {variant}")
    parts = list(scancode.to_bytes(size, "big"))
    if variant == "nec":
        address, command = parts
        return bytes([address, address ^ 0xFF, command, command ^ 0xFF])
    if variant == "nec-x":
        address, second, command = parts
        return bytes([address, second, command, command ^ 0xFF])
    second, address, inverse, command = parts
    return bytes([address, second, command, inverse])


def nec_signal(data, seconds=0):
    """Return how long the light is on (above 0) and off (below 0), in microseconds."""
    signal = [START[0], -START[1]]
    for byte in data:
        for place in range(8):  # the lowest bit goes first
            signal += [SHORT, -(LONG if byte >> place & 1 else SHORT)]
    signal.append(SHORT)
    # While a key is down, only a short signal without a code follows.
    for _ in range(int(seconds * 1_000_000 // PERIOD)):
        signal.append(sum(map(abs, signal)) % PERIOD - PERIOD)
        signal += [REPEAT[0], -REPEAT[1], SHORT]
    return signal


def read_codes(path):
    """Return {key: (variant, scancode)}. Mute is left out."""

    def wrong(message):
        return CodesError(f"{Path(path).name}: {message}")

    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise wrong(f"cannot be read: {error}") from None
    codes = {}
    for part in data.get("protocols", []):
        variant = part.get("variant", part.get("protocol"))
        if part.get("protocol") != "nec" or variant not in VARIANTS:
            raise wrong(f"the protocol {part.get('protocol')} {variant} is not known here")
        for number, name in part.get("scancodes", {}).items():
            if name in MUTE:
                continue
            scancode = int(number, 0)
            nec_bytes(scancode, variant)
            codes.setdefault(key_name(name), (variant, scancode))
    if not codes:
        raise wrong("has no keys")
    return codes


def codes_of(remote, folder=None):
    """Return the codes of the remote control with this name, as the model calls it."""
    path = Path(folder or remotes_folder()) / f"{remote}.toml"
    if not path.is_file():
        raise CodesError(f"nobody described the signals of the remote control {remote}")
    return read_codes(path)


def signal_of(codes, key, seconds=0):
    """Return the signal of a key."""
    if key not in codes:
        raise CodesError(f"the signal of {key} is not known")
    variant, scancode = codes[key]
    return nec_signal(nec_bytes(scancode, variant), seconds)
