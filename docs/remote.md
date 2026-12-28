# CEC and infrared

Two modules work on a device from the outside, as a person or a tv does:

- `cec` reads and sends the messages between a tv and a receiver, over HDMI;
- `ir` presses the keys of the remote control, with infrared.

Both need hardware for a real receiver. There is no code yet for a certain CEC
adapter or infrared transmitter. You connect yours with a small class.

On a real receiver a test that sends a message or presses a key must state at least
`impact="reversible"`. Listening to CEC is safe.

## Turn a module on

Both are off. Turn on what you need, in your `conftest.py` or in a test file:

```python
pytest_plugins = ["dvb_testfarm.modules.cec", "dvb_testfarm.modules.ir"]
```

Without hardware a test that uses the module is skipped, with the reason. It does
not take a device for that.

## CEC in a test

```python
@pytest.mark.dut("receiver", impact="reversible", actions=["cec"])
def test_power_status(dut, cec):
    asked = cec.send("give device power status", to=3)
    answer = cec.wait_for("report power status", after=asked)
    assert answer.data == b"\x00"
```

| Call | Does |
|---|---|
| `cec.send(name, *data, sender=0, to=15)` | Sends a message; the test is the tv unless you say otherwise. 15 is everyone |
| `cec.wait_for(name, *data, sender=None, to=None, after=None, timeout=10)` | Waits for a message and returns the first that fits |
| `cec.find(...)` | Returns all messages so far that fit |
| `cec.messages` | Everything so far, also what the test sent |

The names are those of the HDMI specification, in lower case. A number works too:
`cec.send(0x8F, to=3)`. A message has `time`, `sender`, `to`, `opcode`, `data` and
`name`.

To prove that something is *not* sent, do not wait and see. Ask a question, wait
for the answer, and look at what came before it.

All messages are in the report, with the time in UTC:

```
12:28:16.174  tuner 1 > tv: standby  [30 36]
```

Of a message with a text, such as the name of a tv, the report has only the length.
That text can be the name of a room. The test itself gets it in `data`.

## CEC on the pc

`dvb_testfarm.modules.cec_pc` imitates the driver, so that you can test without
hardware what enigma2 says and does:

```python
from dvb_testfarm.modules.cec_pc import PcObserver


@pytest.fixture
def cec_observer(dut):
    return PcObserver(dut)
```

enigma2 is not modified. It opens `/dev/hdmi_cec`, as on a receiver, and reads and
writes that itself. It has to start again for that, which takes some seconds. The
imitated driver answers nothing: the test is the tv.

It does not show what a real tv does with a message, how the driver of a receiver
behaves, or whether two devices talk at the same time.

## Infrared in a test

```python
@pytest.mark.dut("receiver", impact="reversible", actions=["ir"])
def test_menu(dut, ir):
    ir.press("menu")
    ir.press("KEY_OK", seconds=3)
```

`ir.keys` has the keys of this model. They come from the description of the model,
as `remote.keys`; if that is unknown, the test is skipped. Another key is refused.

`KeyWatch` shows what enigma2 makes of it. It keeps the keys away from the screens,
so pressing them changes nothing. It needs `enigma2.python`:

```python
from dvb_testfarm.modules.ir import KeyWatch

with KeyWatch(dut) as watch:
    ir.press("KEY_OK")
    assert watch.wait_for_key() == ["KEY_OK"]
```

Every key is in the report, as a step and with the time.

**Mute is never sent**, by name or by number, whatever the description of the model
says. The same goes for the mute keys in CEC. Nothing turns that off.

## Connect your hardware

Write a class and return it from a fixture with the right name in your
`conftest.py`. Addresses and passwords stay in your private repository.

```python
from dvb_testfarm.modules.cec import Observer
from dvb_testfarm.modules.ir import Transmitter


class MyObserver(Observer):
    def receive(self):
        """Return what came in since the last call, as (time, frame)."""

    def transmit(self, frame):
        """Put these bytes on the line."""


class MyTransmitter(Transmitter):
    def transmit(self, key, remote, seconds):
        """Send one key, such as KEY_OK, of the remote control `remote`."""


@pytest.fixture
def cec_observer():
    return MyObserver()


@pytest.fixture
def ir_transmitter():
    return MyTransmitter()
```

- `open` and `close` are there too, if you need them.
- The time is that of this computer, in seconds since 1970. An observer with a clock
  of its own has to convert it.
- Raise `NoResult(Reason.CONNECTION, ...)` when the hardware cannot be reached. Then
  the test has no result, instead of failing.
- To forbid a module for a device, add `cec` or `ir` to `forbidden` in
  `devices.yaml`.

Do not connect a tv that is in use: a message for everyone reaches it as well.
