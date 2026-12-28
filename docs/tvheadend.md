# TVHeadend, and a round of servers

[TVHeadend](https://tvheadend.org) is a server for television: it searches channels, collects the
guide, and sends both to other programs. Here it runs in a container. A test gives it a list of
transponders, lets it search a made-up signal, and compares what comes out with what went in.
There is no dish and no receiver. You need Docker, as for [the pc](pc.md).

`devices.yaml`:

```yaml
devices:
  server:
    kind: tvheadend
    impact: reversible # every test has a container of its own
```

`test_channels.py`:

```python
"""Does TVHeadend find what is on air, with a list of ours?"""

from pathlib import Path

import pytest

from dvb_testfarm.clients.kodi import Kodi
from dvb_testfarm.modules.tables import Service
from dvb_testfarm.services.broadcast import broadcast

LIST = Path(__file__).parent / "lists/dvbv5/dvb-s/Example-1A-19.2E"


@pytest.mark.dut("system=tvheadend", impact="reversible")
def test_the_channels_of_a_list(dut, services):
    data = broadcast([Service(101, "News"), Service(102, "Sport")])
    services.start("satip", files={"on_air.ts": data}, beside=dut, frequencies=[11494])

    loaded = dut.load(LIST)
    assert loaded.refused == loaded.left_out == loaded.changed == []

    found = dut.scan()
    assert [channel.name for channel in found.channels] == ["News", "Sport"]
    assert found.silent == ["12188V"]

    with Kodi(beside=dut) as kodi:
        assert kodi.channels(count=2) == ["News", "Sport"]
        assert kodi.play("News").width == 640
```

This is the example in [`examples/servers`](../examples/servers). Start it with

```sh
cd examples/servers
pytest --rootdir=. --dut-impact=reversible
```

`--rootdir=.` is only needed inside a clone of dvb-testfarm, which has settings of pytest itself.
The first time two images are made: that of TVHeadend is downloaded (1.1 GB), and that of Kodi
is built (1.1 GB, a few minutes).

**A test has to say `system=tvheadend`.** A test that names no system is for enigma2, and never
gets TVHeadend; [a system of your own](your-system.md#choose-a-system) says why.

## Your own lists

A list is a file in the format of [dvbv5](https://git.linuxtv.org/dtv-scan-tables.git), with a
`[CHANNEL]` for every transponder. dvb-testfarm brings no real ones: you provide them. Each file
becomes a network with the name of the file. A position at the end of that name, as in
`Example-1A-19.2E`, becomes that of the satellite.

`dut.load(...)` returns:

| Name | What it holds |
|---|---|
| `muxes` | The transponders that TVHeadend has now, in its own order. It calls them muxes |
| `refused` | Transponders that it cannot have, as `NAME, line 7: MODULATION = QAM/63` |
| `adjusted` | Values that TVHeadend has no word for, such as the code rate 6/7. They became `AUTO` |
| `left_out` | Transponders from the lists that it does not have |
| `changed` | Muxes that are different from the lists |

## In a test

| Call | Does |
|---|---|
| `dut.load(path, ...)` | Puts these lists in place of the networks it has. Nothing is searched yet |
| `dut.scan()` | Searches all networks through SAT>IP, makes a channel of everything it finds, and returns `channels` and `silent`: the names of the muxes without a signal. A mux takes 5 to 10 seconds |
| `dut.channels()` | Returns the channels, each with `name`, `service`, `transport` and `network` |
| `dut.guide()` | Collects the guide and returns its events, each with `channel`, `start`, `stop` and `title`. It listens 30 seconds to every mux with a signal |
| `dut.muxes()` | Returns the muxes with all that TVHeadend says about them |
| `dut.ask("serverinfo")` | Makes a call to the API of TVHeadend, with its fields as arguments, and returns the answer. The test fails when TVHeadend refuses |
| `dut.rows("channel/grid")` | The same, for all rows of a table |
| `dut.stop_program()`, `dut.start_program()`, `dut.restart()` | Stop and start TVHeadend. It keeps what it has |
| `dut.run`, `dut.read`, `dut.write` | As at [every place](writing-tests.md). The image has Python, so a script of yours can use the API at `http://127.0.0.1:9981` |

The log of TVHeadend is in the report. Every test gets a new container, and it is gone after the
test, also after Ctrl-C or when pytest is killed. It has no extra rights. Nobody has to log in.

## The signal

The service [`satip`](services.md) plays the part of the dish. `broadcast(channels)` makes a
transponder for it: your own channels, each a `Service` of `dvb_testfarm.modules.tables` with its
events, and all with the picture and the sound of `test.ts`. So what has to come out is known.

- `frequencies=[11494]` gives a signal there only. Without it every frequency has the same one.
- The guide holds at most eight events for each channel.
- `scan(sources={"19.2E": 1})` says which satellite of the server a position is. Without it
  they are numbered in the order of the lists. TVHeadend has four here.

With a real SAT>IP server, give the address of its description. The container then has a way to
your network:

```yaml
devices:
  server:
    kind: tvheadend
    settings: {satip: "http://192.0.2.7:8080/desc.xml"}
```

This was tried with our own server in another container, not with a real one.

## Kodi as a client

`Kodi(beside=dut)` starts Kodi with its client for TVHeadend, `pvr.hts`, in a container that shares
the network of that TVHeadend. It is gone after the `with`.

| Call | Does |
|---|---|
| `kodi.client()` | Says whether pvr.hts is `enabled` and `connected`, and its `version` |
| `kodi.channels(count=2)` | Returns the names of the channels that Kodi has. `count` waits until there are so many |
| `kodi.play("News")` | Plays it for five seconds and returns the size of the picture. The test fails when there is no moving picture |
| `kodi.ask("PVR.GetClients")` | Asks something with the JSON-RPC of Kodi |
| `kodi.log()` | Returns the log of Kodi |

**What `play` proves, and what not.** Kodi received the channel from TVHeadend and decoded it, and
the picture on its screen changed. That screen is pretended (Xvfb), without a graphics card, and
the sound goes nowhere. So this says nothing about hardware decoding, about sound, or about how
smooth it is.

## The round of servers

One command gives the same lists to TVHeadend and to [VDR](vdr.md), and says how each of them did:

```sh
python -m dvb_testfarm.serverround /path/to/lists --signal --json round.json
```

```text
| Client | Check | Outcome | What was seen |
|---|---|---|---|
| tvheadend | lists | passed | 2 lists, 4 muxes, 0 values became AUTO |
| tvheadend | signal | passed | 2 channels and 3 events, as they were sent |
| tvheadend | kodi | passed | pvr.hts 21.2.6, 2 channels, First: 640x360 |
| vdr | lists | passed | 2 lists, 4 channels, 0 double |
| vdr | signal | passed | 2 channels and 3 events, as they were sent |
```

The folder has `dvbv5` and `vdr` in it, each with files in that format, also in folders below.
Fetch the newest ones yourself before a round. The example has a few that were made up, in
`examples/servers/lists`.

| Check | What has to be right |
|---|---|
| `lists` | The client takes every list as it is, and the second time gives the same |
| `signal` | With `--signal`: a made-up transponder comes in over SAT>IP, and the client finds exactly its channels and its guide |
| `scan` | With `--satip URL`: TVHeadend finds channels with a real SAT>IP server. Not for VDR, whose container has no network |
| `kodi` | After `signal` or `scan`: pvr.hts is connected, Kodi has the channels of TVHeadend, and one of them plays |

- `--only "nl-*"` chooses lists by their name, and `--client vdr` a client. Both can be repeated.
- One client that fails does not stop the other.
- The exit code is 0 when all passed, 1 when something failed, and 2 when nothing failed but a
  client had no result, such as without Docker.
- VDR has a tuner for satellite only here, so the made-up transponder is one of a satellite.
