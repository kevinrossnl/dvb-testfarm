# Writing an image

Receivers use the program ofgwrite to write an image. The place `flash` runs the
real ofgwrite, at any commit, on disks that are ordinary files. No receiver is
involved.

**dvb-testfarm cannot write an image to a real receiver yet.** What must be in
order before it may is [below](#a-real-receiver).

## In a test

```yaml
devices:
  flash:
    kind: flash
```

It needs Docker, just as the [pc](pc.md). The setting `name` is what the names of
images and containers start with.

```python
import pytest

from dvb_testfarm.modules.flash import Disk


@pytest.mark.dut("flash.pretend", impact="safe")
def test_second_slot(dut):
    memory = Disk("mmcblk0", ("boot", "kernel1", "rootfs1", "kernel2", "rootfs2"))

    flashed = dut.flash(memory, slot=2, running="/dev/mmcblk0p3")

    assert flashed.written == {"mmcblk0p4": "kernel", "mmcblk0p5": "system"}
```

`flash` makes new disks, lets ofgwrite write a small image, and compares every
byte before and after. The answer has:

| Part | Meaning |
|---|---|
| `written` | What changed, by partition. `kernel` and `system` mean: exactly what is in the image. Something else is described. What is not there still has every byte |
| `device("kernel")`, `device("rootfs")` | The device that ofgwrite chose |
| `calls` | What it asked the system: mount, restart, kill, another program |
| `code`, `output`, `restarted` | How it ended and what it printed |

With `write=False` ofgwrite only looks for the partitions. A test can ask for a
commit with `ofgwrite.commit=76eefe7`; the [replay](../replays/t19_usb_partition_names.py)
does that for the version before and after a commit:

```sh
python -m dvb_testfarm.replay ofgwrite.commit=76eefe7 replays/t19_usb_partition_names.py \
    --dut-config replays/devices.yaml
```

## What is real and what is not

- ofgwrite is built from its own source, without changes to it. A build for a pc
  stops at once, to protect the disk of a computer. `docker/flash/on_a_pc.h` goes
  past that check.
- A small library, `docker/flash/pretend.c`, stands between ofgwrite and the
  system. It leads `/dev`, `/proc` and `/sys` to files we made, and lets a file
  answer as a disk.
- Not covered: the 32-bit build for a receiver, a real kernel, real file systems,
  memory of the older type (`mtd`, `ubi`), Dreambox boot images, and writing the
  system that runs. For that last one ofgwrite stops enigma2 and restarts.
- Versions from 5.0 on need LVGL, a library this recipe does not fetch, so they
  do not build here.

## Why this cannot harm your computer

The container is closed, and that is checked twice: Docker is asked how it made
the container before it starts, and inside, before anything runs, the process
looks at what it can really reach. If something is not right, the outcome is `no
result` and ofgwrite does not run.

| What ofgwrite could do | Why it cannot |
|---|---|
| Write to a disk | There is no disk in the container, and it may not make one: no `--device`, no `--privileged`, no rights (`--cap-drop=ALL`), and not root |
| Write to your files | No folder of the computer is mounted. The container itself is read-only; only `/pretend` can be written, and that is in memory |
| Restart, start another kernel, mount | The kernel refuses that without rights |
| Stop programs | It only sees the processes in its own container |
| Reach a receiver | There is no network |

The library also catches these calls, but only to play a receiver. The safety
does not depend on it.

## A real receiver

`reasons_against` in `dvb_testfarm.modules.flash` returns every reason not to
write an image. All of this must be in order:

- **The slot is a number, 1 or higher.** Slot 0 is what a receiver falls back on.
  For ofgwrite `-m0` even means that it does not look at slots. No slot, `"1"` or
  `"R"` is refused too: nothing is guessed.
- **It is another system** than the one that runs, the one that starts by default
  and the one for recovery. The `STARTUP` files of the receiver tell which those
  are; equal partitions, folders or kernels are refused, whatever the number says.
- **The device is a free test device**, allows disruptive tests and does not forbid
  `flash`. The image is for its model.
- **Somebody approved** this image, in this slot, of this device, today. An
  approval works once.
- **The way back was practised** on this very device: an image that does not start
  was replaced from a distance.
