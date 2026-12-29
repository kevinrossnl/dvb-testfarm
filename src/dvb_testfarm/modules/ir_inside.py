# SPDX-License-Identifier: GPL-2.0-or-later
"""Print the codes that the infrared driver of a receiver knows, as a file for `remotes`.

It runs on the receiver, only reads, and needs Python 3 there and a driver of Linux itself:

    ssh root@RECEIVER python3 - <src/dvb_testfarm/modules/ir_inside.py >codes.toml

A driver can know more than one remote control. Each address is one, and has its own part:
keep the one that is yours. Mute is left out, because dvb-testfarm never sends it.
"""

import fcntl
import glob
import os
import struct
import sys

ENTRY = "=BBHI32s"  # struct input_keymap_entry
EVIOCGKEYCODE_V2 = 2 << 30 | struct.calcsize(ENTRY) << 16 | ord("E") << 8 | 4
BY_INDEX = 1
MUTE = 113


def table(device):
    """Return [(scancode, number of the key)]."""
    found = []
    while len(found) < 5000:
        entry = bytearray(struct.pack(ENTRY, BY_INDEX, 0, len(found), 0, b""))
        try:
            fcntl.ioctl(device, EVIOCGKEYCODE_V2, entry)
        except OSError:
            break
        _, size, _, key, code = struct.unpack(ENTRY, bytes(entry))
        found.append((int.from_bytes(code[:size], sys.byteorder), key))
    return found


def as_nec(scancode):
    """Return the address and the command. Some drivers keep all four bytes of a signal."""
    if scancode <= 0xFFFF:
        return scancode >> 8, scancode & 0xFF
    address, other, command, inverse = scancode.to_bytes(4, "big")
    if address ^ other == 0xFF and command ^ inverse == 0xFF:
        return address, command
    return None


def as_text(found, names):
    """Return the file. `names` is {number: name of the key}."""
    remotes = {}
    for scancode, key in found:
        signal = as_nec(scancode)
        if signal and key != MUTE and key in names:
            remotes.setdefault(signal[0], []).append((signal[1], names[key]))
    lines = []
    for address, keys in remotes.items():
        lines += ["[[protocols]]", 'name = "NAME"', 'protocol = "nec"', 'variant = "nec"']
        lines.append("[protocols.scancodes]")
        lines += [f'{address << 8 | command:#06x} = "{name}"' for command, name in keys]
        lines.append("")
    return "\n".join(lines)


def main():
    sys.path.insert(0, "/usr/lib/enigma2/python")
    from keyids import KEYIDS  # the names, as enigma2 has them

    names = {}
    for name, number in KEYIDS.items():
        names.setdefault(number, name)
    for path in glob.glob("/sys/class/rc/rc*/input*/event*"):
        device = os.open(f"/dev/input/{os.path.basename(path)}", os.O_RDONLY | os.O_NONBLOCK)
        print(as_text(table(device), names))
        os.close(device)


if __name__ == "__main__":
    main()
