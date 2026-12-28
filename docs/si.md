# Service information, and a dish

A broadcaster sends along which channels it has and how to tune to them. This page is about
reading that service information (SI), comparing it, and getting it from more than one satellite,
behind a switch or with a motor.

Reading and comparing needs no receiver. Scanning behind a switch was tried on one receiver, and
the motor only with one that pretends; [what that does not show](#what-this-does-not-show) is at
the end.

## Read a stream

```python
from dvb_testfarm import si

before = si.read_file("saved.ts")
after = si.read_file("later.ts")
assert si.compare(before, after) == []
```

`si.read_file(path)` reads a saved transport stream, and `si.read(data)` one in memory. Make one
with [`dvb_testfarm.modules.tables`](stream.md#which-stream), or use a recording of your own. That
must be the whole transponder, or the tables are not in it. Keep recordings out of git: they are
the work of others.

What comes back is a `Found`:

| Name | What it is |
|---|---|
| `tables` | What every table says, by name: `pat 7`, `nit actual 9`, `nit other 2`, `sdt actual 9:7`, `sdt other 9:8`, `bat 5`, `fastscan 3` |
| `incomplete` | The names of tables of which a part was missed. They are not in `tables` |
| `damaged` | How many sections had a wrong checksum |
| `errors` | What is sent but cannot be right, such as a position that is no number |
| `own_ids` | `(network, transport)` of the transponder itself; `None` when its tables do not agree |
| `satellite("19.2E")` | The transponders that the tables name for that satellite |
| `as_json()`, `Found.from_json(text)` | To keep it. The same tables always give the same text |

The order in which sections came does not matter, and neither does the moment the recording
began. If a table came in two versions, the last complete one counts.

Some operators send a list for a quick search on a pid of their own. Name it to read it too:
`si.read_file(path, pids=[900])`. PMT, EIT and TDT are not read, and of DVB-T2 the frequencies
are not. Nothing is read about encryption.

## Compare

`si.compare(before, after)` returns a list of differences. As text, each says where:

```
sdt actual 9:7: services 101 name: 'News' -> 'News 24'
sdt actual 9:7: there -> not received completely
```

A new version of a table is no difference by itself.

`si.read_list(data)` reads a `satellites.xml` of enigma2, and `si.with_list(listed, sent)`
compares one satellite of it with what is sent:

```python
listed = si.read_list(Path("satellites.xml").read_bytes())["19.2E"]
result = si.with_list(listed, found.satellite("19.2E"))
result.same, result.different, result.only_sent, result.only_listed
```

Two rows are the same transponder when polarisation and stream are the same, the symbol rates
are close, and the frequencies differ by at most half the width of the signal and 2 MHz. `auto`
fits everything.

### The lists of Neutrino

The lists of [Neutrino](neutrino.md) look the same, but some numbers mean something else.
`si.read_neutrino_list(data)` reads them as Neutrino does: a `satellites.xml` to
`{"19.2E": [...]}`, and a `cables.xml` or `terrestrial.xml` to `{name: [...]}`. So two lists of the
same signals can be compared, although the numbers in them differ:

```python
ours = si.read_list(Path("enigma2/satellites.xml").read_bytes())["19.2E"]
theirs = si.read_neutrino_list(Path("neutrino/satellites.xml").read_bytes())["19.2E"]
result = si.with_list(ours, theirs)
assert not (result.different or result.only_sent or result.only_listed)
```

It raises `ValueError` for what Neutrino takes wrongly without a word: a position or a name that is
there twice, a number it does not know, a transponder without a frequency, and more than 255
providers or 239 regions, because it can no longer tell those apart.

On the command line:

```sh
python -m dvb_testfarm.si read saved.ts > saved.json
python -m dvb_testfarm.si compare saved.json later.ts
python -m dvb_testfarm.si list satellites.xml 19.2E saved.ts
```

The code is 0 when nothing differs, 1 when something does, and 2 when it did not work.

## Your own satellites

Which satellites you receive is about your house. Write it in `dish.yaml`, next to the
`devices.yaml` in [your private repository](setup.md), and never in this one. An
[example](../examples/dish.yaml) with made-up numbers is included. That there is a switch or a motor,
and which satellites there are, also goes in `devices.yaml`, as
[`signal.switch` and `signal.satellite`](recording.md#which-signal-is-connected): that is what a test
asks for. `dish.yaml` says how to get there.

Behind a switch:

```yaml
satellites:
  10.0E: {port: 1}
  20.0E: {port: 2}
```

With a motor:

```yaml
motor:
  home: 10.0E
  degrees_per_second: 1.5
  check: {frequency: 11000000, polarisation: h, symbol_rate: 22000000, network: 9, transport: 7}
satellites:
  10.0E: {stored: 1}
  20.0E: {angle: 22.4}
```

A mistake stops the test and names the field, never the value. A satellite that is not in the
file is refused.

For every satellite:

| Field | Meaning |
|---|---|
| `port` | The input of a switch with four inputs (DiSEqC 1.0), 1 to 4 |
| `second_port` | The input of a switch with sixteen inputs (DiSEqC 1.1), 1 to 16 |
| `stored` | The number of the position in the memory of the motor |
| `angle` | The angle of the motor, in degrees from the middle; east is above 0 |
| `calculated` | `true`: calculate the angle from the place of the dish |

With a motor, every satellite needs one of the last three. Leave the fields out for a dish with
one satellite and nothing in between: `10.0E: {}`.

| Field | Meaning | Default |
|---|---|---|
| `motor.home` | Where the dish is when nobody tests | required |
| `motor.degrees_per_second` | How fast it turns; rather too low than too high | required |
| `motor.check` | A transponder that is received at home, with the numbers of its network and transport stream | required |
| `motor.settle` | Seconds to wait after turning | 5 |
| `motor.limit` | No angle beyond this many degrees; not checked for `stored` | 65 |
| `motor.latitude` | Only for `calculated`; south is below 0 | none |
| `motor.longitude` | Only for `calculated`; west is below 0 | none |
| `lnb.low` | Of the LNB, in MHz | 9750 |
| `lnb.high` | The same for the high band | 10600 |
| `lnb.above` | Where the high band begins | 11700 |

To find the values of `motor.check`: scan that transponder with the dish at home, and look at
`own_ids`.

If you use `calculated`, the file says where you live. `stored` and `angle` say less.

## Scan

Turn the module on in your `conftest.py` and say what controls the tuner:

```python
import pytest

from dvb_testfarm.modules.dish import ReceiverDish

pytest_plugins = ["dvb_testfarm.modules.dish"]


@pytest.fixture
def dish_control(dut):
    return ReceiverDish(dut, frontend=0, demux=0)
```

```python
@pytest.mark.dut("receiver", "signal.switch=motor", impact="reversible")
def test_my_list(dut, dish):
    listed = si.read_list(Path("satellites.xml").read_bytes())
    for each in dish.scan("10.0E", listed["10.0E"]):
        assert each.lock is not None, each.transponder
        assert each.found.own_ids
```

`dish.scan(satellite, transponders, seconds=40, pids=())` turns the dish if it has to, and returns
for every transponder the `lock` (seconds until there was a signal, or `None`), what was `found`,
and an `error` when the driver refused the values. It reads for at least 11 seconds, because a
NIT should be sent every 10, and then until all tables are complete. Some operators need longer
than that, so look at `found.incomplete` before you call something gone. `seconds` is the limit.

`ReceiverDish` runs a short Python program on the receiver. It uses a tuner that enigma2 has not
opened, writes no file, and leaves the settings of enigma2 alone. So put the receiver in standby
first. If the tuner is in use, the test has no result.

For something else that has a tuner, such as a computer with a card, write a `DishControl`: its
method `carry_out` gets a list of simple steps. `PretendDish` with a `PretendMotor` needs no
hardware, to try your own `dish.yaml` and scans.

## A motor

- Turning is for tests that say `impact="reversible"`. To forbid it for a device, write
  `dish-motor` in `forbidden`. A switch is no motor: that also works in a safe test.
- A motor does not answer. So at the first scan it always gets a command, also when the dish may be
  there already, and the wait is as long as from the farthest satellite in `dish.yaml`.
- After the test the dish goes back to `motor.home`, also when the test failed. Then
  `motor.check` must be received with the right numbers. Otherwise the test has no result: `not
  restored`, and the dish may not be where it was.
- When pytest is killed, or the computer goes off, nobody turns the dish back. The next test that
  turns it does.
- Commands that store something in the motor, set its limits or let it turn without an end are
  not there.
- **The lock is on the receiver, not on the dish.** If more receivers use one dish, make sure that
  only one round turns it, and that nobody is watching.
- enigma2 remembers where it turned the dish itself. Choose as `motor.home` the satellite on which
  you leave it.

## What this does not show

- No motor has been turned by this code yet, only the one that pretends. The commands are those of
  DiSEqC 1.2, as enigma2 sends them.
- The switch with four inputs was tried on one receiver, a second switch never.
- Unicable and JESS are not supported, so neither is a motor with such an LNB.
- Whether a tuner locks with wrong values differs for each receiver: some find the modulation
  and the FEC by themselves. So a lock does not prove that a list is right in every detail.
