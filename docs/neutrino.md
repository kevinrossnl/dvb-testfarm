# Neutrino

A receiver can run Neutrino instead of enigma2. The lock, the backup, the comparison, putting
back and the logs then work as [on any receiver](receiver.md); read that page first. This one
says what is different.

**Tried on one receiver**: a Coolstream Trinity Duo with an image of NI (neutrino-images). There
it looked around, put lists in place and took them back, and went to standby and back. The rest
is tried on a Neutrino that pretends, made from the source of NI.
[What is not known](#what-is-not-known) is at the end.

## Set up

In `devices.yaml`:

```yaml
devices:
  test-receiver:
    kind: receiver
    system: neutrino
    model: kronos_v2
    address: 192.0.2.10
    settings:
      key_file: ~/.ssh/testfarm
      known_hosts: ~/.ssh/testfarm-known-hosts
      min_free_mb: 5
```

- The receiver needs ssh with a key, and `wget`.
- The web interface must be on, and answer the receiver itself without a password. In the images
  of 2025 that is how it comes. Without it Neutrino cannot be stopped, and a test that changes
  something ends with `no result`.
- `min_free_mb` is 10 if you leave it out. An image in a small internal flash can have less.

In a test, name the system. Without that a test runs on enigma2 only:

```python
import pytest


@pytest.mark.dut("system=neutrino", impact="safe")
def test_the_plugin_is_there(dut):
    assert b"name=" in dut.read("/var/tuxbox/plugins/example.cfg")
```

`dut.read`, `dut.run`, `dut.write`, `dut.keep`, `dut.restart()`, `dut.stop_program()` and
`dut.start_program()` do what they do for enigma2. So do [`dut.sleep()` and
`dut.wake()`](receiver.md#standby), through the web interface; each then rests 15 seconds,
[for the drivers](#what-is-not-known). `dut.python`, [screens](screens.md) and
`dvb_testfarm.settings` do not work here.

## The web interface

```python
from dvb_testfarm.connect.neutrino import NeutrinoWeb


@pytest.mark.dut("system=neutrino", impact="safe")
def test_it_is_on(dut):
    assert NeutrinoWeb(dut).get("/control/standby") == "off\n"
```

`get(path, *words, **arguments)` returns the answer as text: `get("/control/standby", "on")` asks
for `/control/standby?on`. Without an answer, or when Neutrino refuses, the test fails with
`NoAnswer`. The first call waits up to 60 seconds until the web interface has started.

The call is made on the receiver itself, so it needs no open port. The number of the port comes
from the settings of Neutrino. As with [OpenWebif](openwebif.md#on-a-receiver), only calls that
surely change nothing go through in a safe test on a receiver, such as `/control/channellist`, or
`/control/standby` without a word behind it. All others raise `PermissionError`.

## What is looked at

| What | Where |
|---|---|
| Settings, compared by name | `/var/tuxbox/config/neutrino.conf` |
| Lists, channels, dishes, timers | the rest of `/var/tuxbox/config` |
| Plugins | `/var/tuxbox/plugins` |
| The program | `/usr/bin` and `/usr/share/tuxbox`, by size and time |
| The image | `/.version` or `/etc/image-version` |

All of the first three is put back after a reversible test. This may change by itself:

| Name | Why |
|---|---|
| `file:/var/tuxbox/config/timerd.conf` | Neutrino writes its timers again when it starts, with other numbers |
| `file:/var/tuxbox/config/zapit/zapit.conf` | Neutrino stores the last channel when it goes to standby |

The receiver is busy during a recording, with a connection to port 31339 (a stream to another
device), and when any timer starts within `quiet_minutes`: also one that changes the channel or
switches the receiver off.

The version in the report is that of the image, such as `NI-2026.1-g0abcdef`. The commit in it is
not one of Neutrino, so the report names no commit.

## How it is stopped

The script `/etc/init.d/start_neutrino` watches Neutrino. Depending on how that ends, it starts it
again, switches the receiver off, or restarts it. So dvb-testfarm lets the script stand still, asks
Neutrino through `/control/restart` to end, and ends the script when Neutrino is gone. Neutrino
saves its settings then. If it does not end within 50 seconds, such as with a question on the
screen, the script goes on and nothing has changed.

Neutrino is never killed: some drivers do not survive that. If something else than
`start_neutrino` started it, it is not stopped, because nobody knows what happens then.

## Lists to search with

[An example](../examples/test_neutrino_lists.py) tries a `satellites.xml`, `cables.xml` and
`terrestrial.xml` that your program made:

```sh
NEUTRINO_LISTS=lists python -m pytest examples/test_neutrino_lists.py \
    --dut-config devices.yaml --dut test-receiver --dut-impact=reversible
```

- Without a receiver: every list is [read as Neutrino reads it](si.md#the-lists-of-neutrino).
- On the receiver: Neutrino starts with the list and goes on. After `satellites.xml` it also still
  knows every dish that was set up, and saves its channels under the names of the new list.
  **Neutrino forgets a dish when its satellite is not in the list.**

It does not search for channels.

## What is not known

- Only one receiver was used, for a few rounds. Neutrino may change more by itself on another one;
  add it to [`expected_changes`](receiver.md) until it is here.
- That receiver restarted by itself once: a test had switched standby four times within seconds
  through `NeutrinoWeb`, and Neutrino was stopped right after that. The next round put back what
  was left. It did not happen again with 15 seconds of rest, tried once; the cause is not proven.
  With `NeutrinoWeb` you have to wait yourself.
- Neutrino writes its messages to the serial console. Only a `neutrino*.log` in `/tmp` is read, for
  images that make one.
- Many receivers with Neutrino have `/var` on storage of its own. There only the folders above are
  looked at; `dut.write` and `dut.keep` put back other files as usual.
- When Neutrino crashes, the script restarts some receivers. The report says that the receiver was
  restarted, not why.
- The newer web interface of NI may refuse `/control/restart` without a login. Then the receiver is
  only good for safe tests.
- The port of streams is 31339 unless somebody chose another one. That is not looked up.
- Other images with Neutrino may start it in another way, and then it is not stopped.
