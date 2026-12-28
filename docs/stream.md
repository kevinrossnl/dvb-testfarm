# A stream instead of a dish

With the need `pretend-tuner`, enigma2 on the pc, or in [an image](images.md), has
three tuners: satellite, cable and terrestrial. A test decides what is on air. enigma2
itself then searches, fills the EPG, records and notices that the signal is gone, with
its own code and without a receiver.

```python
import pytest

from dvb_testfarm.modules import tables
from dvb_testfarm.modules.stream import PretendTuner, Transponder


@pytest.mark.dut("enigma2.python", "pretend-tuner", impact="safe")
def test_search(dut):
    channels = [tables.Service(101, "News", number=1), tables.Service(102, "Sport")]
    data = tables.stream(tables.basic(tsid=1, onid=0x20FA, services=channels), seconds=10)
    cable = Transponder("dvb-c", frequency=306000, data=data, rate=tables.RATE)
    tuner = PretendTuner(dut)
    tuner.on_air(cable)

    found = tuner.scan(cable)

    assert [name for name, reference in found] == ["News", "Sport"]
```

| Call | Does |
|---|---|
| `on_air(transponder, ...)` | Replaces everything that is on air |
| `scan(transponder, ..., network_search=False)` | Opens the search of enigma2 and returns `[(name, reference)]` |
| `scan_list("dvb-s", position=192)` | Lets enigma2 search with [its own list](#with-the-list-of-enigma2) |
| `use_lists(satellites=data, position=192)` | Gives enigma2 other lists, and restarts it |
| `play(reference)` | Changes to a channel |
| `events(reference)` | Returns the EPG of a channel: `[(start, seconds, title)]` |
| `signal(False, CABLE)`, `signal(True, CABLE)` | Takes the signal of a tuner away, and gives it back |
| `locked()` | Whether enigma2 says that the channel has a signal |
| `asked()` | What enigma2 asked of the tuners: every frequency with its `details`, every DiSEqC command |

A tuner only gets a lock when the frequency is right, and for a satellite the
polarisation, the band and the symbol rate as well. For the rest, make it
[strict](#a-strict-tuner). The satellite is at 10.0 east, unless you choose another
`position`, behind a universal LNB. The stream starts at its beginning at every lock and is
repeated without end, so a test does not depend on the moment.

## With the list of enigma2

`scan` searches what the test names. `scan_list` searches what is in the list of enigma2,
with the functions that its own search screens use. So it shows whether a list is right,
such as a `satellites.xml` that your program made:

```python
@pytest.mark.dut("enigma2.python", "pretend-tuner", impact="safe")
def test_my_list(dut):
    tuner = PretendTuner(dut)
    tuner.use_lists(satellites=Path("satellites.xml").read_bytes(), position=192)
    tuner.on_air(
        Transponder(
            "dvb-s",
            11493750,
            data,
            tables.RATE,
            "h",
            22000000,
            strict={"generation": 2, "modulation": "8psk", "fec": "2/3"},
        )
    )
    assert tuner.scan_list("dvb-s", position=192)
```

- `use_lists` takes `satellites`, `cables` and `terrestrial`, each as bytes. `position` is
  where the dish points, in 0.1 degree east: 192 is 19.2E, -8 is 0.8W. enigma2 starts
  again, because it reads its lists at a start. Leave this call out if your program has
  put the list there itself.
- `scan_list("dvb-t", region="Example")` takes one part of `terrestrial.xml`. For `dvb-c` it
  is the provider in the settings, or the first one.
- It searches every transponder of that list. One that is not on air takes some seconds, so
  use a short list. An empty list makes the test fail.

## A strict tuner

A real tuner gets no lock when the list has the wrong modulation. This one does, unless
the transponder is `strict`. Only what you name has to be right:

| `strict` | Values | For |
|---|---|---|
| `generation` | `1` or `2`: DVB-S or DVB-S2, DVB-T or DVB-T2 | satellite, antenna |
| `modulation` | `qpsk`, `8psk`, `16apsk`, `32apsk`, `16qam` to `256qam` | all |
| `fec` | such as `3/4` | all; for the antenna that of the high priority |
| `stream` | The number of the stream (ISI); `None` is a transponder without streams | satellite |
| `pls` | The code of the stream, as enigma2 gives it to the driver | satellite |
| `bandwidth` | In MHz, such as `8` | antenna |
| `plp` | The number of the PLP | antenna |

What enigma2 leaves to the tuner is right too: FEC and bandwidth everywhere, modulation for
cable and antenna. Two streams at one frequency are two transponders with another `stream`.
`asked()` shows in `details`, with the same words, what enigma2 did ask for.

This is stricter than some receivers, which find out more by themselves.

## Which stream

- **Made here.** `dvb_testfarm.modules.tables` makes the tables PAT, PMT, NIT, BAT,
  SDT, EIT and TDT. `Table(pid, sections, every, first)` says how often a table is
  sent, so a test can also make a network that is slow, or wrong.
- **[`test.ts`](../media/README.md)**, with picture and sound that are generated.
- **A recording of your own**: `Transponder(..., data=data, rate=rate_of(data))`. It
  must be the whole transponder, or the tables are not in it. Do not put
  recordings in git: they are the work of others. The events in it are in the
  past, and enigma2 leaves those out of its EPG.

## AutoBouquetsMaker

The need `autobouquetsmaker`, or `autobouquetsmaker.commit=bd9786c`, puts that
plugin next to enigma2, as [OpenWebif](openwebif.md). It reads the tables itself,
from the pretended demux. `replays/t13_sdt_idle_timeout.py` is an example.

## What this does not test

- There is no kernel, no driver and no real tuner. Whether a receiver can receive
  something, how long a lock takes and what its driver does wrong, you only see
  on that receiver.
- No picture and no sound: what goes to the decoder is thrown away. Teletext,
  subtitles, radio text and playing a recording do not work either.
- No descrambling, no rotor, no unicable, and one tuner of each kind.

## How it works

enigma2 opens `/dev/dvb/adapter0/...`. A small library, loaded before the others,
gives it a socket to a program that plays the part of the driver. enigma2 is not
changed. No kernel module is loaded and the container gets no extra rights. The
files are in `docker/pc/pretend-tuner`.
