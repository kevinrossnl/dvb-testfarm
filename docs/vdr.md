# VDR

[VDR](https://www.tvdr.de) is another program for a receiver, with lists of channels of its own.
Here it runs in a container, as Debian has it. A test gives it a list, and sees what VDR makes of
it. There is no tuner and no picture: this is about the lists. You need Docker, as for
[the pc](pc.md).

`devices.yaml`:

```yaml
devices:
  desk:
    kind: vdr
    impact: reversible # every test has a container of its own
```

`test_lists.py`:

```python
"""Does VDR take the lists of every country, and is the second time the same?"""

import os
from pathlib import Path

import pytest

from dvb_testfarm.services.vdr import by_country

# Your own lists: VDR_LISTS=/path/to/lists pytest
LISTS = by_country(os.environ.get("VDR_LISTS") or Path(__file__).parent / "lists")


@pytest.mark.dut("system=vdr", impact="reversible")
@pytest.mark.parametrize("country", LISTS)
def test_lists_of_a_country(dut, country):
    first = dut.load(*LISTS[country])

    assert first.channels
    assert first.refused == []
    assert first.changed == []
    assert dut.load(*LISTS[country]) == first
```

This is the example in [`examples/vdr`](../examples/vdr). It changes the channels of VDR, so start it
with

```sh
cd examples/vdr
pytest --rootdir=. --dut-impact=reversible
```

`--rootdir=.` is only needed inside a clone of dvb-testfarm, which has settings of pytest itself.
The first time an image is built, which takes a minute or so. A start of VDR and a stop take
about four seconds together.

**A test has to say `system=vdr`.** A test that names no system is for enigma2, and never gets
VDR; [a system of your own](your-system.md#choose-a-system) says why.

## Your own lists

The example has three small lists that were made up. dvb-testfarm brings no real ones: you
provide them. To use yours in the example:

```sh
VDR_LISTS=/path/to/lists pytest --rootdir=. --dut-impact=reversible
```

- A list is a file in the format of `channels.conf` of VDR: one channel on a line, and lines that
  begin with `:` for a group. Lines with only a transponder are channels too.
- `by_country(folder)` finds the files with a name such as `nl-NAME.conf`: two small letters for the
  country, and a hyphen. Folders below it count too, so `dvb-c/nl-ONE.conf` and
  `dvb-t/nl-TWO.conf` are both for `nl`. It leaves out everything else, such as a list
  of a satellite. Without any such file it raises an error.
- Another order or other names? Give the paths to `dut.load` yourself. It takes any number of
  lists.

Keep your lists out of a public repository when you may not share them.

## What VDR made of it

`dut.load(...)` returns:

| Name | What it holds |
|---|---|
| `channels` | The channels that VDR has now, each as a line of `channels.conf`, without the groups |
| `refused` | The lines that VDR cannot read, as `line 3: TEXT`. The number is that in all lists together |
| `left_out` | The lines that it can read and does not have. Usually that channel is there already: VDR keeps one for each identity (source, network, transport stream and service), and lists of one country often overlap |
| `changed` | The channels that VDR writes in another way than the lists |

**With one line that VDR cannot read, it has no channels at all.** It starts and goes on, and only
its log tells. So look at `refused` in every test; `channels` is then empty, and everything
else is in `left_out`. This is how VDR 2.6.9 does it.

## In a test

| Call | Does |
|---|---|
| `dut.load(list, ...)` | Stops VDR, puts these lists in place of its channels, and starts it. A list is a path on your computer, or bytes |
| `dut.channels()` | Returns the channels that VDR has now |
| `dut.svdrp("LSTC 1")` | Gives a command of SVDRP, the language in which VDR can be asked something, and returns the lines of the answer. The test fails when VDR refuses |
| `dut.stop_program()`, `dut.start_program()`, `dut.restart()` | Stop and start VDR. It keeps its channels |
| `dut.run`, `dut.read`, `dut.write` | As at [every place](writing-tests.md) |

The log of VDR is in the report.

- Every test gets a new container, with VDR and without channels. It is gone after the test, also
  after Ctrl-C or when pytest is killed. It has no network and no extra rights.
- `UpdateChannels` is 0, so that VDR changes no channel by itself.
- VDR needs a tuner to start. The plugin `satip` plays that part, and it is switched off.

The setting `name` changes what the names of images and containers start with. The images stay;
list them with `docker images dvb-testfarm-vdr`.
