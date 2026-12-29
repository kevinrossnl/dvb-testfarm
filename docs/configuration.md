# Configuration

Your devices are described in `devices.yaml`. That file holds your addresses and
habits, so keep it in a private repository of your own, not in this one. An
[example](../examples/devices.yaml) is included.

dvb-testfarm reads the file only when a test uses the `dut` fixture. It looks in
the root directory of pytest; `--dut-config=FILE` points to another file. Without the file
such a test is skipped. If you also gave an option that starts with `--dut`, you clearly
expected a device: then the run stops with an error that names the folder.

A mistake stops the run before the first test. The message names the field:

```
ERROR: devices.yaml: devices.test-receiver.windows[0].from: must be a time like 22:00
```

It never shows the value, because that could be a password in the wrong place.
Fields that dvb-testfarm does not know are refused.

## A device

```yaml
devices:
  test-receiver:
    kind: receiver
    address: 192.0.2.10
    role: free
```

| Field | Meaning | Default |
|---|---|---|
| `kind` | The kind of place, see [below](#kinds-of-places) | required |
| `system` | What a receiver runs: `enigma2`, [`neutrino`](neutrino.md) or [your own](your-system.md) | `enigma2` |
| `model` | The name of the model | none |
| `address` | Host name or address, without a login | none |
| `properties` | What the device offers, see [below](#properties) | none |
| `labels` | Your own words, to choose with `--dut-label` | none |
| `role` | `free`: a test device. `in-use`: somebody uses it; every run needs your consent | `in-use` for a receiver, `free` for the rest |
| `windows` | The hours in which it may be used | always |
| `forbidden` | Actions that no test may do, such as `mute` or `reboot` | none |
| `impact` | The most a test may do: `safe`, `reversible` or `disruptive` | `safe` |
| `max_wait` | How many seconds to wait when somebody else is using it | 600 |
| `on_unhealthy` | What to do when the health check fails: `set-aside`, `recover` or `warn` | `set-aside` |
| `settings` | Settings of this kind of place | none |

### Time windows

```yaml
windows:
  - {from: "22:00", to: "06:00", days: [fri, sat], timezone: Europe/Amsterdam}
```

A window may pass midnight. `days` are the days on which the window *starts*:
this one is open on Saturday at 03:00, but not on Friday at 03:00. Without
`days` it is every day. The time zone is required, because the computer that
runs the tests may be in another one. The window counts when a test starts; a
test that is running is not stopped.

### An unhealthy device

- `set-aside`: the device is not used again in this run.
- `recover`: the place tries once to repair it. If that fails, it is set aside.
- `warn`: you get a warning and the test runs anyway.

A device that cannot be put back in its old state after a test is always set
aside.

## Properties

A property is a name with a value: `true`, a number, a text, or a list of those.

```yaml
properties:
  tuners: 2
  signal.satellite: [19.2E, 28.2E]
  power.metering: true
```

Tests ask for these names. Those that start with `signal.` say
[what is connected](recording.md#which-signal-is-connected), and only the known ones are
accepted. The properties of a module start with the name of
the module. A place can also have properties by itself; what you write here
wins. `kind`, `model`, `receiver` (is it a real receiver?) and `system` (what it runs) are
always filled in.

## Secrets

Write only the *name* of a secret in `devices.yaml`, in capitals:

```yaml
settings:
  password: {secret: TEST_RECEIVER_PASSWORD}
```

(`password` is only an example; a kind of place lists the settings it knows.)

The value comes from

1. the environment variable with that name (in CI: a secret of the platform);
2. otherwise the file you give with `--dut-secrets=FILE`, with lines like
   `TEST_RECEIVER_PASSWORD=...`. That file must be outside any git repository.

A literal value in a field that looks like a secret is refused, and so is an
address with a login in it. A device whose secret has no value is not used; the
tests that need it are skipped and say so.

dvb-testfarm replaces the value by `***` in reports, tracebacks, captured
output, logs, warnings and JUnit XML, also in common other spellings such as
base64. A secret therefore needs at least 4 characters. It cannot hide

- what another program prints straight to your screen with `-s` or
  `--capture=tee-sys`;
- files that a test writes itself, and what you look up in a debugger (`--pdb`);
- pieces of a secret, or a secret you encoded in another way. Pass such a text
  to `dvb_testfarm.secrets.hide` first.

## On the command line

| Option | Meaning |
|---|---|
| `--dut NAME` | Run on this device. May be repeated |
| `--dut-label LABEL` | Run on devices with this label |
| `--dut-need NEED` | Run on devices that offer this, such as `tuners>=2` |
| `--dut-impact IMPACT` | Run tests up to this impact; the default is `safe` |
| `--dut-allow-in-use NAME` | Agree that this device is used, for this run only |
| `--dut-repeat N` | Repeat a test without a result at most N times; the default is 1 |
| `--dut-config FILE` | Another file than `devices.yaml` |
| `--dut-secrets FILE` | The file with secrets |
| `--dut-supply FILE` | Begin no test during a [power cut](power-cut.md); the file describes your UPS |
| `--dut-if-changed` | [Do not run](#only-when-something-changed) when nothing changed since a round that passed |

An option and its value may be written with `=` or with a space.

`--dut-allow-in-use` works only when you type it. In `addopts` or in the
variable `PYTEST_ADDOPTS` it is refused: consent is for one run.

## Only when something changed

A round every night tests the same thing again if nobody changed anything. With
`--dut-if-changed` it then stops at once, with success:

```
nothing changed since the round of 2026-01-02 02:19 UTC, which passed
```

It compares the commit of the tests, your plugin, the image, the versions of enigma2, the
devices, the options and dvb-testfarm itself. The round does run

- when the last one like it did not pass;
- when there are changes that are not in git, because it cannot see what they were;
- with a receiver, which can have changed by itself.

Leave it out now and then, such as once a week: what is not on this list, such as your
computer or Docker, can change too. A round that was skipped has an empty report. What it
remembers is in `~/.local/state/dvb-testfarm/rounds`.

## How a place is chosen

1. The place must offer everything the test needs. If it runs [another system](your-system.md)
   than enigma2, the test must name that: `system=NAME`.
2. If any place without a receiver can do that, the test never runs on a
   receiver. This also holds when that place cannot be used at the moment. To
   run it on a receiver anyway, ask for it: `--dut NAME` or
   `--dut-need receiver`. A label is not enough.
3. Impact, role, time window, forbidden actions and secrets must allow it.
4. The place with most of the test's preferences wins. If places are equal, one
   without a receiver wins, and then the first in the file.

If nothing is left the test is skipped, with the reason for every device.

## Kinds of places

| Kind | What it is |
|---|---|
| `pc` | [enigma2 on the pc](pc.md), in a container |
| `image` | [The image of a receiver](images.md), in a container |
| `pc-imitation` | [enigma2 on the pc that takes itself for another model](compat.md) |
| `receiver` | [A real receiver](receiver.md), reached with ssh |
| `multiboot-receiver` | [The same, with disruptive tests in another image](multiboot.md) of that receiver |
| `flash` | [ofgwrite on disks that only pretend](flash.md); no receiver is involved |
| `satip-client` | [satip-client on the pc](services.md#satip-client-on-the-pc), to test a tuner over the network |
| `vdr` | [VDR](vdr.md) in a container, for lists of channels |
| `tvheadend` | [TVHeadend](tvheadend.md) in a container, for lists, channels and the guide |

Another package can add a kind of place. It is off until you allow it:

```yaml
enable: [name-of-the-kind]
```

Such a package registers a class that extends `dvb_testfarm.places.base.Place`
in the entry point group `dvb_testfarm.places`. The class describes every step.
[A system](your-system.md) and [a plug](multiboot.md#a-plug-of-your-own) of another package are
allowed in the same way.
