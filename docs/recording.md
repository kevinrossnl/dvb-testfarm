# Searching, recording, the clock and two devices

On the pc, enigma2 searches and records with [tuners that only pretend](stream.md).
This page is about what comes with it: storage that goes away, the clock, the signal
that is connected to a receiver, and a test with two devices.

None of this has been tried on a real receiver yet. What is missing for that, is at
the end of every section.

## Which signal is connected

A tuner does not say what hangs on it. Write it down in `devices.yaml`:

```yaml
properties:
  tuners: 2
  signal.satellite: [19.2E, 28.2E]
  signal.switch: diseqc-1.0
```

| Property | Value |
|---|---|
| `signal.satellite` | One or more positions, such as `19.2E` or `0.8W` |
| `signal.cable` | `true` |
| `signal.antenna` | One or more of `dvb-t`, `dvb-t2` |
| `signal.switch` | What is between the dish and the tuner, one or more of `22khz`, `diseqc-1.0`, `diseqc-1.1`, `unicable`, `jess`, `motor` |

`false` means that it is not there, and so does leaving it out. Another name or value
stops the run, because a test that is skipped over a typing mistake looks like one that
does not apply.

```python
@pytest.mark.dut("signal.antenna=dvb-t2", impact="safe")
def test_antenna(dut): ...
```

Without that signal the test is skipped, and nothing is asked of the receiver. The place
`pc` offers none of these: there a test puts something on air itself.

This is what you wrote, not what is there. A cable that came loose is not noticed.

## Storage that goes away

The need `unreliable-storage` gives enigma2 on the pc a folder that can fail:

```python
from dvb_testfarm.modules.usbswitch import PretendUsbSwitch

pytest_plugins = ["dvb_testfarm.modules.usbswitch"]


@pytest.fixture
def usb_switch(dut):
    return PretendUsbSwitch(dut, "/media/hdd")


@pytest.mark.dut("enigma2.python", "unreliable-storage", impact="reversible")
def test_it(dut, usb):
    usb.off(while_writing=True)
    ...
    usb.on()
```

While it is off, writing and reading fail with an input/output error, and a program that
looks at a file it has mapped is stopped by the kernel with `SIGBUS`. Names of files are
still known, and new files can be made. A small library in front of the C library does
this, in `docker/pc/unreliable-storage`. The container gets no extra rights.

For storage that is only full, use [`full_disk`](#a-folder-that-is-full).

`replays/t15_recording_write_error.py` uses both. A disk that does not answer stopped
enigma2 before the repair. A disk that is only full did not.

**What this does not show.** On a receiver the kernel decides what still works after a
usb disk is pulled out: which pages it has in memory, whether the file system becomes
read-only, when the disk disappears from the list, and under which name it comes back. A
driver can also hang, and then a program waits instead of getting an error. None of that is
imitated.

### A folder that is full

```python
@pytest.mark.dut("enigma2.python", impact="reversible")
def test_settings_on_a_full_disk(dut, full_disk):
    disk = full_disk("/etc/enigma2", free_kb=8)
    ...  # what does not fit fails with "No space left on device"
    disk.free(1000)
```

`full_disk(folder, free_kb=0)` works on the pc and in [an image](images.md), for one folder
in a test. What is in the folder stays. `disk.free(kb)` changes how much room is left, and
returns it: a multiple of 4 kB.

The folder moves to the small disk in memory that every container has, of 64 MB, and a link
takes its place. So it is the kernel that refuses. Do this before the program opens files
there: a file that is open already does not move.

### A usb switch

A `UsbSwitch` is the connection point for hardware that disconnects a disk. Write the
method `switch(on)`, and return yours from the fixture `usb_switch`. `usb` guards it:

- it refuses as long as something is written, unless the test says `while_writing=True`;
- on a receiver the test must be `disruptive`;
- the disk is connected again after the test, whatever happened;
- `usb-switch` in `forbidden` forbids it for a device.

Still open: a switch, and a look at how the file system is after it came back.
`usb.wait_until_mounted(dut, folder)` waits for the disk, but does not check it.

## The clock

```python
pytest_plugins = ["dvb_testfarm.clock"]


@pytest.mark.dut("enigma2.python", "settable-clock", impact="reversible")
def test_timer(dut, clock):
    clock.move(hours=1)  # or clock.set(datetime(..., tzinfo=UTC))
```

`clock.now()` is the time on the device, and `clock.off()` how many seconds it differs
from what it would have been.

On the pc all programs in the container share a clock of their own; that of the computer
never changes. enigma2 may set it too. It looks at its timers every 100 seconds, so tell it
to look now: `session.nav.RecordTimer.calcNextActivation()`. The times of files and the
time since the start do not change.

### How it always comes back

The clock is put back to what it was, plus the time that passed. That is measured with the
time since the start of the device, which nobody can set.

| What happens | What puts it back |
|---|---|
| The test ends, or fails | The fixture. It then reads the clock; more than 3 seconds off is `no result: not restored` |
| The connection or the computer is lost | A small program on the device itself, 15 minutes after the first change |
| The next test comes earlier | That test, before it starts |
| The device restarts | Not us: the device takes the time from a transponder, a time server or its front panel |

### On a receiver

Give it the property `settable-clock: true` to allow this. `clock` in `forbidden` forbids
it. The test must state at least `impact="reversible"`. It is refused when there are timers,
because they would start or be lost.

This is what the source of enigma2 (openATV) says; it was not tried on a receiver:

- **A clock that is two minutes or more off stays.** With the time of the transponder,
  enigma2 then keeps its own time and remembers the difference for that transponder. Below
  two minutes it takes the time of the transponder. The first time after its start it
  always does. The tests check this on the pc.
- **With a time server** (`config.misc.SyncTimeUsing=1`), `ntpd` puts the clock right at the
  next turn, `config.misc.useNTPminutes` minutes after the last one. A test must fit in
  between, or switch that off and on again.
- **The wrong time can end up in the front panel.** enigma2 writes its time to
  `/proc/stb/fp/rtc` when it stops, and at every turn of the time server. It can take it
  from there later. So that clock is put right as well when it is more than a minute off.
  Some models have `/dev/dbox/fp0` instead; that one is left alone.
- **Do not restart the receiver while the clock is wrong**, for the same reason.

## Two devices

```python
@pytest.mark.dut("tuners>=2", impact="safe")
@pytest.mark.other_dut("signal.cable")
def test_both(dut, other_dut): ...
```

`other_dut` is always another device than `dut`. Its mark has needs, and `prefer`. The
impact and the actions of the `dut` mark count for both. On the pc, describe two devices
of the kind `pc`; each test gets two containers.

Two rounds that each hold one receiver and wait for the other one would never end. So every
round takes the receivers in the order of their addresses, whatever they are called and
whichever is `dut`. **Write the address of a receiver in the same way on every computer**: a
name on one and a number on the other can give another order. Then the rounds wait until
`max_wait` is over, and one of them ends with `no result: busy`.

If the second device is busy or not healthy, the first one is put back and released.
The result has `dut.other_place`, `dut.other_commit` and so on for the second one.
[Replays](pc.md#before-and-after-a-commit) change the commit of `dut` only.
