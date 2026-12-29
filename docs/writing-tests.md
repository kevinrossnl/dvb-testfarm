# Writing tests

A test that uses the `dut` fixture gets a device under test. A mark says what it
needs:

```python
import pytest


@pytest.mark.dut("tuners>=2", prefer=["power.metering"], impact="safe")
def test_two_tuners(dut): ...
```

Tests without `dut` run as if dvb-testfarm was not there.

| Argument | Meaning |
|---|---|
| the first ones | What the device must offer. Without it the test is skipped |
| `prefer` | What you would like. The place with most of it wins |
| `impact` | `safe`, `reversible` or `disruptive` |
| `does` | What the test does, in one sentence. Required for a disruptive test |
| `actions` | Actions that somebody may forbid, such as `["reboot"]` |

A need has one of three forms:

| Form | Fits when |
|---|---|
| `power.metering` | the property is there and is not false, 0 or empty |
| `signal.satellite=19.2E` | the value, or one of the values, is this one |
| `tuners>=2` | the number, or one of the numbers, is at least this |

`receiver` asks for a real receiver. Only do that when the test cannot work
without one.

Marks on a module, a class, a test and a parameter add up. The `impact` closest
to the test counts.

## How disruptive is it?

- `safe`: changes nothing.
- `reversible`: changes something that can be put back, such as a setting.
- `disruptive`: may be hard to undo, such as writing an image.

Only safe tests run by default. For the others you need both the option
`--dut-impact` and the same `impact` for that device in `devices.yaml`. Before a
disruptive test starts, pytest shows what it `does`.

**A test that does not state its impact never runs on a receiver**, whatever the
options. Elsewhere it runs as a safe test. So you can start simple on the pc,
and nothing reaches a real device by accident.

## What you can do with a device

These work the same at every place, so one test can run on the pc and on a
receiver:

| Call | Does |
|---|---|
| `dut.run(["uname", "-m"], timeout=30)` | Runs a command; the answer has `code`, `stdout` and `stderr` |
| `dut.read("/etc/issue")` | Returns the content of a file, as bytes |
| `dut.write("/tmp/example", b"text")` | Writes a file; it is put back after the test. State at least `reversible` |

A place can offer more. Ask for that with a need, so that the test is skipped
elsewhere.

## The four outcomes

| Outcome | Meaning | JUnit XML | Repeated |
|---|---|---|---|
| passed | | | no |
| failed | The software under test, or the test itself, is wrong | `<failure>`, or `<error>` from a fixture | no |
| no result | The test farm went wrong | `<error>`, message with `no result:` | yes, see `--dut-repeat` |
| skipped | No place fits, or the test skipped itself | `<skipped>` | no |

The reason of `no result` is `busy`, `unhealthy`, `connection`, `interrupted`,
`not restored`, `power` or `error`. `interrupted`, `not restored` and `power` are never
repeated. A mistake in your own fixture counts as failed.

If the device cannot be put back after a test that passed, the outcome is `no
result`: something is not as the test says. A test that failed stays failed.

Every test case in the JUnit XML has properties: `dut.outcome`, `dut.reason`,
`dut.place`, `dut.kind`, `dut.system`, `dut.model`, `dut.impact`, `dut.repeated_after`, and as
far as the place knows them `dut.version`, `dut.commit`, `dut.image`,
`dut.drivers`, `dut.python` and `dut.shell`; for a plugin that was added
`dut.NAME.commit`. `dut.remarks` holds what you have to know although the test
passed, such as a new error in the log of the device. The summary of pytest
shows the same. For a series, use `pytest.mark.parametrize`: every combination
gets its own result.

## Waiting

Do not pause for a fixed time. Wait for what should happen, with a limit:

```python
from dvb_testfarm.wait import wait_until

wait_until(lambda: dut.screen() == "Menu", timeout=10, what="the menu")
```

It returns as soon as the answer is true. After the limit it raises
`TimeoutError`, and the test fails. (`screen` is only an example.)

## Good to know

- After every test the logs are fetched, the state is put back and compared, and
  the device is released. That also happens after a failure or Ctrl-C.
- Tests with a device do not work with pytest-xdist yet. They fail with a clear
  message; your other tests run as usual.
- A test can have [two devices](recording.md#two-devices).
- A `dut` fixture of your own, or of another plugin, takes the place of this one.
