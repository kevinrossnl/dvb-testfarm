# Late answers and random keys

Two ways to find crashes that an ordinary test does not meet.

## An answer that comes too late

enigma2 starts other programs for slow work: search for Wi-Fi, mount a disk,
install a package. When the answer comes, the user may have closed the screen.
`SlowProgram` takes the place of such a program, and the test decides when it
answers:

```python
import pytest

from dvb_testfarm.late import SlowProgram


@pytest.mark.dut("enigma2.python", impact="reversible")
def test_close_while_searching(screens, files, dut):
    program = SlowProgram(dut, files, "/sbin/iwlist")
    screen = screens.open("my Wi-Fi screen")
    search = program.wait_for_start()

    screen.close()
    if search.is_running():  # some screens stop the program, others forget it
        search.answer("the output", code=0)

    screens.current()  # raises Enigma2Crash if the answer crashed enigma2
```

| Call | Does |
|---|---|
| `SlowProgram(dut, files, path)` | Replaces this program, also one that is not there. `files` puts the real one back |
| `program.wait_for_start()` | Waits for the next start, and returns it |
| `start.words` | What came after the name of the program |
| `start.is_running()` | Whether it still waits for an answer |
| `start.answer(text, code=0)` | Lets it print the text and end, and waits until enigma2 has noticed |

Every start waits until you answer it. A whole example:
`replays/t10_late_wifi_scan.py`.

## Random keys

```python
import pytest

from dvb_testfarm.monkey import Monkey


@pytest.mark.dut("enigma2.python", impact="reversible")
def test_an_hour(screens):
    done = Monkey(screens, seed=1, journal="round.jsonl").run(minutes=60)

    assert done.growth < 20  # MB per hour
```

Use `run(keys=500)` for a number of keys instead of a time. A round needs an
enigma2 of its own, so it does not run on a receiver yet.

**The same seed gives the same keys.** A key depends on the seed and its number,
not on the screen, the time or the version of Python. If enigma2 crashes, the
round stops and the test fails with the crash, the last keys, and how to press
them again:

```
to press the same keys again, on a new device, such as a new container:
  Monkey(screens, seed=2).run(first=1, keys=311)
```

The keys are the same, but a screen can still depend on the clock. If the crash
does not come back, compare the screens in both journals.

**A crash that you know already** need not end the round. `known` holds a part of
its text, or several; an empty text fits every crash, to collect them all:

```python
Monkey(screens, seed=1, known=["Components/ConfigList.py:77"]).run(minutes=60)
```

The round then waits until enigma2 goes on, starts it again if it ended, and
counts the crash in its result. The journal has the traceback.

**After an interruption it goes on.** The journal gets a line for every key.
Start the same test with the same journal, and the round goes on after the last
key; the minutes of before count. On the pc the container is new then, so the note
after a crash starts at the first key in that container. Another seed, or
another version of enigma2, begins a new round. So does a round that was done or
that crashed; its journal is kept with `.previous` behind the name.

**Memory over time.** Twice a minute the round writes down the memory, the
processor time and the open files of enigma2. They are in the report, in the
journal, and in what `run` returns:

| Part of the result | Holds |
|---|---|
| `usage` | All samples; `table()` returns them as text |
| `growth` | MB per hour in the second half, `None` if the round is too short to say. If a known crash ended enigma2, only the longest time without a restart counts. In the first half every screen opens for the first time, and that costs memory once |
| `screens` | How often a key was pressed on every screen |
| `known` | The known crashes, and how often |
| `avoided` | Which keys were left out, and why |
| `summary()` | Two lines about all this |

`tests/endurance/test_hour.py` does a round in [enigma2 on the pc](pc.md); its
first lines say how to start it.

## What it stays away from

A round never erases, writes the flash, installs, or stops enigma2. A key that
could do that is left out, and the next one follows:

- on a screen for that, such as the factory reset, only EXIT is pressed;
- a line that opens such a screen is not chosen, not by its number either. What
  counts is what the line opens in the code, so this works in every language;
- a question gets no answer but EXIT, because "yes" may do anything;
- the keys for power, volume, mute and record are never pressed.

The list is `AVOID` in `src/dvb_testfarm/monkey.py`, a regular expression. Add
your own with `Monkey(screens, seed=1, avoid=AVOID + "|my.?plugin")`. With
`avoid=None` no screen or line is left out, but questions still are. The list
goes by names: a plugin that erases something without asking, under a harmless
name, is not recognised.
