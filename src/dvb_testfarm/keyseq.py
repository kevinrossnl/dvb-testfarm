# SPDX-License-Identifier: GPL-2.0-or-later
"""Press keys with exact times between them, a number of rounds. See docs/compare.md.

A sequence is a text, so that the report can show it and a test can repeat it:

    exit +120 exit +120 exit +500 green

The number is the time in ms from one key to the next. `:long` holds a key down.
"""

import json
import re
from dataclasses import dataclass, field
from importlib.resources import files as package_files

import pytest

from .crash import Crash, Enigma2Crash
from .places.pc import Enigma2Error
from .report import evidence
from .screens.control import KEY, REFUSED_ON_RECEIVER
from .wait import wait_until

JOURNAL = "/tmp/dvb-testfarm-keys"
GAP = re.compile(r"\+(\d+)")
ANSWER_LIMIT = 10  # seconds for enigma2 to press the last key, and to answer after it


@dataclass(frozen=True)
class Key:
    name: str
    gap: int = 0  # ms since the key before it, or since the start
    long: bool = False


@dataclass(frozen=True)
class KeySequence:
    keys: tuple

    @classmethod
    def parse(cls, text):
        keys, gap = [], None
        for word in text.split():
            if match := GAP.fullmatch(word):
                if gap is not None:
                    raise ValueError(f"two times in a row in {text!r}")
                gap = int(match[1])
                continue
            name, colon, how = word.partition(":")
            if not KEY.fullmatch(name) or (colon and how != "long"):
                raise ValueError(f"not a key or a time such as +120: {word!r}")
            if keys and gap is None:
                raise ValueError(f"there is no time before {word!r} in {text!r}")
            keys.append(Key(name, gap or 0, bool(how)))
            gap = None
        if gap is not None or not keys:
            raise ValueError(f"a sequence must end with a key: {text!r}")
        return cls(tuple(keys))

    def __str__(self):
        words = []
        for number, key in enumerate(self.keys):
            if number or key.gap:
                words.append(f"+{key.gap}")
            words.append(f"{key.name}:long" if key.long else key.name)
        return " ".join(words)

    def moments(self):
        """Return for every key when it is pressed, in ms since the start."""
        total, found = 0, []
        for key in self.keys:
            total += key.gap
            found.append(total)
        return found


@dataclass(frozen=True)
class Press:
    """One key that was pressed."""

    key: Key
    planned: int  # ms since the start
    at: float
    screen: str  # which was open just before


class CrashedInRounds(Enigma2Crash):
    """enigma2 crashed in some of the rounds, or in all. `rounds` tells which."""

    def __init__(self, rounds):
        super().__init__(next(iter(rounds.crashes.values())))
        self.args = (str(rounds),)
        self.rounds = rounds


@dataclass
class Rounds:
    """What came of a number of rounds."""

    sequences: list  # the first round has the first one, and so on, again and again
    total: int = 0
    crashes: dict = field(default_factory=dict)  # by the number of the round
    presses: dict = field(default_factory=dict)

    def sequence(self, number):
        return self.sequences[(number - 1) % len(self.sequences)]

    @property
    def latest(self):
        """The largest difference in ms between when a key had to come and when it came."""
        return max(
            (press.at - press.planned for one in self.presses.values() for press in one),
            default=0,
        )

    def __str__(self):
        text = f"crashed in {len(self.crashes)} of {self.total} rounds"
        if self.crashes:
            number, crash = next(iter(self.crashes.items()))
            text += f"\nfirst in round {number}, of: {self.sequence(number)}\n{crash}"
        return text

    def table(self):
        """Return when every key came, for the rounds that say something."""
        lines = [f"{self}", "", f"No key came more than {self.latest:.0f} ms late."]
        shown = [*self.crashes, *list(self.presses)[-1:]]
        for number in dict.fromkeys(shown):
            crashed = ", crashed" if number in self.crashes else ""
            lines += ["", f"round {number}{crashed}: {self.sequence(number)}"]
            lines += ["  planned  pressed  key            open before it"]
            for press in self.presses.get(number, ()):
                name = f"{press.key.name}:long" if press.key.long else press.key.name
                lines.append(f"  {press.planned:7}  {press.at:7.0f}  {name:13}  {press.screen}")
        return "\n".join(lines)


class Keys:
    """Plays sequences on the enigma2 of one test."""

    def __init__(self, screens):
        self.screens = screens
        self.dut = screens.dut
        self._source = package_files(__package__).joinpath("keyseq_inside.py").read_text("utf-8")

    def _ask(self, call):
        return self.dut.python(f"{self._source}\nresult = {call}\n")

    def _pressed(self, sequence):
        """Return the keys that were pressed, also when enigma2 is gone."""
        lines = [json.loads(line) for line in self.dut.read(JOURNAL).splitlines()]
        planned = zip(sequence.keys, sequence.moments(), strict=True)
        return [
            Press(key, moment, line["at"], line["screen"])
            for (key, moment), line in zip(planned, lines, strict=False)
        ]

    def play(self, sequence):
        """Press the keys, whatever screen is open, and return what was pressed.

        A crash is raised as Enigma2Crash.
        """
        sequence = self._checked(sequence)
        evidence.step(f"press with exactly these times between the keys, in ms: {sequence}")
        return self._play(sequence)

    def _checked(self, sequence):
        if isinstance(sequence, str):
            sequence = KeySequence.parse(sequence)
        refused = REFUSED_ON_RECEIVER & {key.name for key in sequence.keys}
        if refused and self.dut.receiver:
            raise ValueError(f"the key {refused.pop().upper()} is never sent to a receiver")
        return sequence

    def _play(self, sequence):
        planned = zip(sequence.keys, sequence.moments(), strict=True)
        keys = [[f"KEY_{key.name.upper()}", moment, key.long] for key, moment in planned]
        # As JSON in a text: true and false are not Python.
        words = json.dumps({"keys": keys, "journal": JOURNAL})
        if unknown := self._ask(f"play(session, **json.loads({words!r}))"):
            raise ValueError(f"enigma2 has no such key: {', '.join(unknown)}")
        limit = sequence.moments()[-1] / 1000 + ANSWER_LIMIT
        try:
            wait_until(lambda: self._ask("is_done(session)"), limit, "the last key")
            self.screens.current()  # enigma2 still works, and shows a screen
        except Exception:
            self.screens.watch.look()  # if enigma2 crashed, that is the reason
            raise
        self.screens.watch.look()
        return self._pressed(sequence)

    def rounds(self, count, sequence, prepare):
        """Call `prepare` and play the sequence, this many times. Return the `Rounds`.

        With a list of sequences every round plays the next one.
        After a crash enigma2 is started again, and the next round follows. In the
        end CrashedInRounds says in how many rounds that happened.
        """
        if count < 1:
            raise ValueError("at least one round")
        several = isinstance(sequence, (list, tuple))
        done = Rounds([self._checked(one) for one in (sequence if several else [sequence])])
        for number, one in enumerate(done.sequences[:count], 1):
            times = len(range(number, count + 1, len(done.sequences)))
            evidence.step(
                f"{times} x press with exactly these times between the keys, in ms: {one}"
            )
        try:
            for number in range(1, count + 1):
                prepare()
                sequence = done.sequence(number)
                try:
                    done.presses[number] = self._play(sequence)
                except (Enigma2Crash, Enigma2Error) as error:
                    crash = getattr(error, "crash", None)
                    done.crashes[number] = crash or Crash("", "it ended", "", str(error))
                    done.presses[number] = self._pressed(sequence)
                    with self.screens.stopped():
                        pass
                done.total = number
        finally:
            evidence.log("key presses", done.table())
        if done.crashes:
            raise CrashedInRounds(done)
        return done


@pytest.fixture
def keys(screens):
    """Press keys with exact times between them. See docs/compare.md."""
    return Keys(screens)
