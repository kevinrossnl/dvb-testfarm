# How long something takes

`Timing` measures an action before a change and after it. The report then shows both,
the difference and the spread:

```python
import pytest

from dvb_testfarm.perf import Timing


@pytest.mark.dut("enigma2.python", impact="reversible")
def test_the_menu_stays_fast(screens, files, dut):
    def open_the_menu():
        screens.open("main menu").close()

    timing = Timing("open the menu")
    timing.before(open_the_menu)
    files.put("/usr/lib/enigma2/python/Plugins/Extensions/Example/plugin.py", NEW)
    dut.restart()
    timing.after(open_the_menu)

    timing.check(slower=0.2)
```

| Call | Does |
|---|---|
| `Timing(name)` | Starts a measurement; the name is in the report |
| `timing.before(action, runs=5, warm_up=1, reset=None)` | Measures the action, a function without arguments, before the change |
| `timing.after(action, ...)` | Measures it after the change, and puts both in the report |
| `timing.check(slower=0.2)` | Fails when it became more than 20% slower |
| `timing.change` | How much longer it takes, as a share: 0.1 is 10% slower, -0.5 is twice as fast |
| `timing.times` | All values in seconds, with the keys `before` and `after` |

- `runs` is how many times count. More runs say more about the spread.
- `warm_up` is how many runs come first and do not count: the first one often loads files
  that stay in memory.
- `reset` brings things back to the start before every run, outside the time.
- `check` compares the middle value of each (the median). As long as the times before and
  after overlap the difference can be chance, and the test passes. It needs at least 2 runs.
- The measurement is in the report also when `check` fails. The limit is yours: what is
  too slow depends on your device.

To compare two versions of enigma2 there is `both.measure`, in
[a replay](compare.md#before-and-after-a-commit). To hand over values that you measured in
another way, such as memory or the size of a file, there is
[`evidence.measure`](report.md#measurements).

## Without the time of the connection

A command on a receiver goes over ssh, and that alone takes about half a second. With
`on_device` the device itself measures, in hundredths of a second:

```python
from dvb_testfarm.perf import Timing, on_device


def test_update(dut):
    timing = Timing("read the lists")
    timing.before(lambda: on_device(dut, ["my-script", "--check"]))
    ...
```

`Timing` uses the time that `on_device` returns. An action of your own can do the same: let
it return `Seconds(1.23)`, from the same module. A command that fails is an error, not a
measurement.

## Private names

The name of a measurement can hold a private word. In the
[public report](report.md#what-is-public) it becomes `***`, like everywhere else.
