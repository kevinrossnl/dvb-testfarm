# SPDX-License-Identifier: GPL-2.0-or-later
"""The part of keyseq.py that runs inside enigma2. It presses keys at their moment.

The main loop of enigma2 keeps the time, as between two questions of a test much
more time passes. Every key is written to a file at once: after a crash nobody
can ask any more.
"""

import json
import time

REMOTE = "dreambox advanced remote control (native)"  # the name every keymap accepts
MAKE, BREAK, LONG = 0, 1, 3
PLAYER = "dvb_testfarm_player"


class Player:
    def __init__(self, session, keys, journal):
        from enigma import eActionMap, eTimer

        self.session = session
        self.keys = keys  # [number, moment in ms, long]
        self.journal = journal
        self.actions = eActionMap.getInstance()
        self.position = 0
        self.timer = eTimer()
        self.timer.callback.append(self.press)
        self.began = time.monotonic()
        self.wait()

    def now(self):
        return (time.monotonic() - self.began) * 1000

    def wait(self):
        """Wait for the next key, counted from the start: a late one delays no other."""
        if self.position < len(self.keys):
            self.timer.start(max(0, round(self.keys[self.position][1] - self.now())), True)

    def press(self):
        number, _, long = self.keys[self.position]
        dialog = self.session.current_dialog
        line = {"at": round(self.now(), 1), "screen": type(dialog).__name__ if dialog else ""}
        with open(self.journal, "a") as file:
            file.write(json.dumps(line) + "\n")
        self.position += 1
        self.wait()  # first, because the key may end in an error
        for flag in (MAKE, LONG, BREAK) if long else (MAKE, BREAK):
            self.actions.keyPressed(REMOTE, number, flag)


def play(session, keys, journal):
    """Begin with the keys, as [name, moment in ms, long]. Return the names it does not know."""
    from keyids import KEYIDS

    unknown = sorted({name for name, _, _ in keys if name not in KEYIDS})
    if not unknown:
        with open(journal, "w"):
            pass
        keys = [[KEYIDS[name], moment, long] for name, moment, long in keys]
        setattr(session, PLAYER, Player(session, keys, journal))
    return unknown


def is_done(session):
    player = getattr(session, PLAYER, None)
    return player is None or player.position == len(player.keys)
