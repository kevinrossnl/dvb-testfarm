# Disruptive tests: another image, the plug and the serial console

A disruptive test may break the image it runs in. So on a receiver it never runs in the
image you use. It runs in a *test image*: another image, in another slot of the same
receiver. Whatever happens, the receiver ends in its default image.

This works on receivers that can start more than one image and that know a start for one
time only. It has been tried on one receiver, the Vu+ Solo 4K, with openATV as default and
OpenPLi as test image. The plug in Home Assistant has switched that receiver off and on once, in
its default image. The serial console has been tried without hardware only.

## How it works

`STARTUP` says which image starts by default. **dvb-testfarm never writes that file.** To
start a test image it copies the file of that slot, such as `STARTUP_4`, to
`STARTUP_ONCE`, and restarts. The receiver itself removes `STARTUP_ONCE` while it starts.
So the start after that is the default image again, also when nobody asks for it.

1. The lock, the backup, the health check and the state, all in the default image.
2. The checks [below](#what-is-checked-first).
3. A note on the disk with the lock: `dvb-testfarm.start`, with the slot and the
   fingerprint of `STARTUP`.
4. `STARTUP_ONCE`, a restart, and a look whether the right image runs.
5. The test, in the test image.
6. The logs of the test image, and then a restart to the default image.
7. The state is compared with that of step 1, `STARTUP` included.

What a test changes in the test image stays there. Do not keep anything in it.

## Set up

Use `kind: multiboot-receiver`. It does everything that [`receiver`](receiver.md) does. Safe
tests run in the default image, as ever.

```yaml
devices:
  test-receiver:
    kind: multiboot-receiver
    address: 192.0.2.10
    role: free
    impact: disruptive
    settings:
      key_file: ~/.ssh/testfarm
      known_hosts: ~/.ssh/testfarm-known-hosts
      lock_dir: /media/hdd
      test_slots: [4]
```

| Setting | Meaning | Default |
|---|---|---|
| `test_slots` | The slots with an image that a test may break. Never 0, and never the default image | none |
| `start_minutes` | How long a start may take | 6 |
| `allow_new_kernel` | `true`: also start a kernel that never started here, see [below](#when-it-does-not-come-back) | `false` |
| `power_plug` | What switches the power: `home-assistant`, or [a plug of your own](#a-plug-of-your-own) | `home-assistant` |
| `power_url` | The address of Home Assistant | none |
| `power_switch` | The name of the plug there, such as `switch.test_receiver` | none |
| `power_sensor` | What measures its power, such as `sensor.test_receiver_power` | none |
| `power_token` | An access token, as `{secret: NAME}` | none |

The test asks for a slot or an image, or takes the first that fits:

```python
@pytest.mark.dut("multiboot.image=openatv", impact="disruptive", does="Removes all plugins")
def test_without_plugins(dut): ...
```

`multiboot`, `multiboot.slot=4` and `multiboot.image=NAME` are the needs. The name is
`distro` in `/usr/lib/enigma.info` of that image. `dut.slot` is the slot, and `dut.slots()`
says what is in every slot. It is read on the receiver each time, never remembered.

To forbid all this for a device, add `reboot` to `forbidden`; `power` and `console` forbid
those.

## What is checked first

Nothing is written until all of this is in order:

- The slot is not 0, not the default image, not a way back such as `STARTUP_RECOVERY`, and
  does not share a kernel with one of those.
- The receiver runs its default image, records nothing and installs nothing.
- The receiver removes `STARTUP_ONCE` by itself. dvb-testfarm looks for that in the first
  part of the start, `/boot/STARTUP.cpio.gz`. If it is not there, the test is refused.
- There is an image in the slot, and it accepts your login key.
- The host key of that image is in your `known_hosts`. The key is read from the slot, over
  the connection with the default image. So a new image is confirmed in two ways: by what you put
  in the file, and by what is on the disk.
- Its kernel started here before.

The last three can only be read when the storage of the slot is already mounted, as it is
in `/boot` on receivers that start with kexec. dvb-testfarm does not mount anything.

## When something goes wrong

| What | What happens |
|---|---|
| The test fails, or Ctrl-C | The logs, and then the default image |
| The power fails during the test | The receiver starts its default image. The rest of the test is not run there; there is no result |
| Your computer stops | The next round, from any computer, finds the note, fetches the logs and goes back. Not while the test image records something: then there is no result, `busy` |
| Your computer slept, and somebody else has the lock now | Nothing is restarted or switched off any more, and the message says who has it |
| The test image does not answer | The plug, if there is one. Otherwise a message that you have to do it |
| `STARTUP` changed during the test | Nothing is restarted, because nobody knows what would start. The message has what is in it now |

### When it does not come back

There is one case that cannot be repaired from a distance. The receiver removes
`STARTUP_ONCE` only after the kernel *of the test image* has started. A kernel that hangs
before that leaves the file where it is, and then every start tries the same kernel, also
after switching off and on. Only the menu of the receiver at the start, with the remote
control, gets you out of it.

So a kernel that never started here is refused. Start a new image by hand first, or set
`allow_new_kernel` while you are near the receiver. Kernels that started are kept in
`WORK_DIR/NAME/started-kernels.json`.

## Power

```python
pytest_plugins = ["dvb_testfarm.modules.power"]


@pytest.mark.dut("receiver", impact="disruptive", does="Cuts the power", actions=["power"])
def test_power_cut(dut, power):
    power.cycle()
```

| Call | Does |
|---|---|
| `power.off()`, `power.on()` | Switches |
| `power.cycle()` | Switches off, waits 10 seconds, switches on |
| `power.cycle(lost=True)` | The same for a receiver that does not answer; it must be silent for 2 minutes |
| `power.is_on` | Whether the plug is on |
| `power.watts(timeout=180)` | Waits for a new measurement, and returns the watts |
| `power.deep_standby(below=1.0)` | Waits until the receiver uses less than that, and returns the watts |

The plug is described in the `settings` of the device. An
[example](../examples/power.yaml) with made-up names is included. The address, the names and
the name of the secret belong in your private repository, and the token itself outside git: see
[secrets](configuration.md#secrets). Without a plug these tests are skipped.

**Nothing switches unless the receiver allows it.** That is off by default. It takes both of
these in `devices.yaml`, as for every disruptive test, and a plug that is described is not
enough:

```yaml
role: free           # nobody uses it
impact: disruptive   # a test may do this to it
```

Without them it is refused, also with `--dut-allow-in-use` and also when a receiver hangs and
the plug would bring it back. `forbidden: [power]` closes it for a receiver that does allow
other disruptive tests.

Switching also takes a disruptive test: in a test that states less, it is refused. Typing on the
[serial console](#the-serial-console) takes at least a reversible one.

**The power stays on while the receiver writes.** It is refused while a program runs that
writes an image or a package, and while a disk is written to. Before the power goes off, the
logs are fetched. After the test the power is switched on again. When the plug does not
answer, that is tried for a minute; then the message says that the power may still be off.

A write that begins just after the last look, in the second before the plug switches, cannot
be seen. Nor can writes to flash memory without a disk (UBI), except by the program that does
it. If your computer stops while the power is off, nobody switches it on again.

That a receiver is silent does not prove that it is in deep standby. Only a measurement does.
With a plug that does not measure, the outcome is *no result: deep standby cannot be proven*.
Many plugs only send a measurement now and then, so `watts` can take a while.

### A plug of your own

For another plug than one in Home Assistant, write a class. This one uses a command:

```python
"""The plug `outlet`: a power strip with a command of its own."""

import subprocess

from dvb_testfarm.modules.power import Plug

COMMAND = ["outlet-control"]


class Outlet(Plug):
    required = ("power_switch",)

    def __init__(self, number):
        self.number = number

    @classmethod
    def from_settings(cls, settings):
        if not settings["power_switch"].isdecimal():
            raise ValueError("power_switch must be the number of an outlet")
        return cls(settings["power_switch"])

    def _do(self, word):
        done = subprocess.run(
            [*COMMAND, self.number, word], check=True, capture_output=True, text=True, timeout=30
        )
        return done.stdout.strip()

    def switch(self, on):
        """Switch, and return when it is done."""
        self._do("on" if on else "off")

    def is_on(self):
        """Tell whether it is on."""
        return self._do("state") == "on"
```

pytest finds it by its name in `pyproject.toml` of your package. Install that package where
dvb-testfarm is, and again after a change of these lines:

```toml
[project.entry-points."dvb_testfarm.plugs"]
outlet = "my_outlet:Outlet"
```

Then allow it and choose it. Like a [kind of place](configuration.md#kinds-of-places) of another
package it is off until you name it in `enable`; before that nothing of it is loaded:

```yaml
enable: [outlet]
devices:
  test-receiver:
    settings:
      power_plug: outlet
      power_switch: "3"
```

| Part of a plug | Meaning |
|---|---|
| `switch(on)`, `is_on()` | Required |
| `required` | The settings that it cannot do without |
| `from_settings(settings)` | Makes one. `settings` has all the names above that start with `power_`; what is not given is `None`. `power_token` is a secret: `reveal()` returns the value. Leave it out if there is nothing to set |
| `measures = True`, `watts(since=0)` | If it measures: the watts, or `None` when there is no measurement from after `since` (seconds since 1970) |
| `open()`, `close()` | Around its use, if there is something to do |

There are no other settings than those five. Give them the meaning that fits your plug. When it
cannot be reached, raise `NoResult(Reason.CONNECTION, "why")` from `dvb_testfarm.outcome`: then
the test has no result, instead of a failure. After any error, switching on again is tried for a
minute.

For the tests in one folder a fixture is enough: name it `power_plug` and return the plug. To
bring a receiver back that does not answer, only the settings are used.

## The serial console

`dvb_testfarm.modules.console` has the fixture `console`, and `PretendLine` to try a test without
hardware.

```python
from dvb_testfarm.modules.console import PretendLine


@pytest.fixture(scope="session")
def console_line():
    return PretendLine("loader 1.0\n", {"help\n": "commands: boot\n"})


def test_loader(dut, console):
    console.wait_for("loader")
    console.send("help\n")
    assert console.wait_for("commands: (.*)")[1] == "boot"
```

All that the console says is in the report.

For a real receiver use `SerialLine`. It needs pyserial: `pip install pyserial`.

```python
from dvb_testfarm.modules.console_serial import SerialLine


@pytest.fixture(scope="session")
def console_line():
    return SerialLine("rfc2217://serial.example.com:4001", speed=115200)
```

| Address | What it is |
|---|---|
| `/dev/serial/by-id/...` or `COM3` | A port of this computer. A name in `by-id` stays the same when you plug it in again |
| `rfc2217://host:port` | A port of another computer, with [ser2net](https://github.com/cminyard/ser2net). The speed is set from here |
| `socket://host:port` | The same without the speed: the other computer sets it |

A small computer near the receivers with ser2net gives each port a number in the network:

```yaml
connection: &receiver
  accepter: telnet(rfc2217),tcp,4001
  connector: serialdev,/dev/serial/by-id/NAME,115200n81,local
  options:
    max-connections: 3
    trace-read: '/var/log/ser2net/receiver-\Y-\m-\D.log'
```

- **Whoever reaches that port reaches the receiver,** without a password, often as root. Let
  only the computer that runs the tests through.
- With `max-connections` you can look while a test runs. `trace-read` keeps what the receiver
  says from the moment that somebody connects.
- A connector with 9 pins is RS-232. Pins on a board mostly are 3.3 V, and RS-232 breaks them.

For another kind of line extend `Line`, with `receive` and `send`.
