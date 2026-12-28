# SPDX-License-Identifier: GPL-2.0-or-later
"""Stands in for the start of a receiver with more than one image.

It follows the two parts of the real start. The first reads STARTUP_ONCE, or else
STARTUP, and starts the kernel that it names. Only then, with that kernel, the second
part removes STARTUP_ONCE. A kernel that hangs in between leaves the file where it is.

Usage: fake_boot.py HOME [reboot|power]
"""

import json
import os
import shutil
import sys
import time
import uuid
from pathlib import Path

OWN = ("etc", "usr", "home", "var")  # what every image has for itself


def start(home):
    root, state = home / "root", home / "boot.json"
    known = json.loads(state.read_text())
    boot = root / "boot"
    known["starts"] += 1
    once = boot / "STARTUP_ONCE"
    line = (once if once.exists() else boot / "STARTUP").read_text()
    words = dict(word.partition("=")[::2] for word in line.split() if "=" in word)
    slot = words["rootsubdir"].removeprefix("linuxrootfs")
    if slot in known["hangs"]:
        state.write_text(json.dumps({**known, "running": None}))
        (home / "down").write_text("0")
        return
    if known["keeps_once"]:  # the power failed before the disk had it
        known["keeps_once"] -= 1
    else:
        once.unlink(missing_ok=True)

    if known["running"] != slot:
        for name in OWN:
            # The images that do not run are in their folder on the disk.
            if known["root_of"] is not None:
                shutil.move(root / name, folder(home, known["root_of"]) / name)
            shutil.move(folder(home, slot) / name, root / name)
        known["root_of"] = slot
    known["running"] = slot
    known["slots_started"].append(slot)
    state.write_text(json.dumps(known))
    (root / "proc/cmdline").write_text(f"kexec=1 rootwait rw {line.strip()}\n")
    (root / "proc/sys/kernel/random/boot_id").write_text(f"{uuid.uuid4()}\n")
    (root / "proc/uptime").write_text("500.25 9.00\n")
    shutil.copy(root / "etc/hostkey", home / "hostkey")
    (home / "down").unlink(missing_ok=True)


def folder(home, slot):
    # The default image is not in a folder; where the test keeps it does not matter.
    return home / "default" if slot == "0" else home / f"root/boot/linuxrootfs{slot}"


def main():
    home, how = Path(sys.argv[1]), sys.argv[2]
    known = json.loads((home / "boot.json").read_text())
    if how == "reboot" and known["running"] in known["cannot_restart"]:
        return
    start(home)


if __name__ == "__main__":
    lock = Path(sys.argv[1]) / "starting"
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
            break
        except FileExistsError:
            time.sleep(0.01)
    try:
        main()
    finally:
        lock.unlink()
