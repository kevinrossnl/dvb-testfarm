# The image of a receiver, in a container

The place `image` runs a test in a real image for a receiver, without the
receiver. The files are those of the image: its own enigma2, Python, shell,
package manager and certificates. The place `pc` cannot show how software
behaves with those; a receiver can, but it is slower and somebody may be using
it.

## What you need

- the same as for the place [`pc`](pc.md), but about 2 GB of disk space;
- an image that you downloaded from its makers. dvb-testfarm does not contain
  one and does not fetch one;
- Docker that can run programs for 32-bit ARM. Docker Desktop can. On another
  computer, this must print `armv7l`:

  ```sh
  docker run --rm --platform linux/arm/v7 debian:trixie-slim uname -m
  ```

  If it says `exec format error`, install the emulation of your system, such as
  the package `qemu-user-static` of Debian and Ubuntu. That changes the computer
  for everybody who uses it, so dvb-testfarm does not do it for you.

```yaml
devices:
  example-image:
    kind: image
    impact: reversible
    settings:
      file: ~/images/example_usb.zip
```

| Setting | Meaning | Default |
|---|---|---|
| `file` | The image: the zip file for a usb stick, or the `rootfs.tar.bz2` in it | required |
| `name` | What the names of images and containers start with | `dvb-testfarm-image` |
| `cpus` | How many processors a test may use | all |
| `variant` | Whose image it is: `openatv`, `openpli`, `openvix`, or another name that the image gives itself. A test can ask for it with `enigma2.variant=openpli` | not checked |
| `enigma2` | `false`: [only the files](#only-the-files), without starting enigma2 | `true` |
| `plugin` | [Your own plugin](your-plugin.md): a folder or a package | none |
| `plugin_at` | Where a folder with `plugin.py` belongs, such as `Extensions/Example` | |

The first test makes a Docker image of the file, in about a minute. **That
Docker image holds closed files of the receiver: never publish it.** It stays on
your computer until you remove it with `docker rmi`.

It works for images of 32-bit ARM receivers that hold a `rootfs.tar`. Images for flash
memory (ubi, nfi, jffs2) and for MIPS or 64-bit ARM are refused with a message.

These versions were really run, on 23 December 2026, all for the Vu+ Solo 4K:

| Image | What was run | What is different |
|---|---|---|
| openATV 8.0.1, build 20261223 | everything on this page | |
| OpenPLi 10.0, build 20261220 | everything except another commit, a backup, and only the files | The plugin BluetoothSetup is left out. Its driver is a closed library that ends enigma2 when there is no chip |
| OpenViX 6.9, build 009 | the same as OpenPLi 10.0 | It draws with OpenGL ES, see [below](#what-it-cannot-do) |
| OpenPLi 9.2, build 20261214 | screens, pictures, broken files, a crash, and only the files | |

**OpenViX fetches Mesa.** The first test with an image that draws with OpenGL ES gets that
library from the servers of Debian, once. The Docker image grows by about 230 MB. With another
image nothing is fetched for drawing.

Another image can want something else of its drivers, and then enigma2 stops while it
starts. The end of its log is in the message. For scripts and packages you do not need
enigma2, so then use only the files.

## In a test

`run`, `read`, `write` and `python` work as at the place `pc`. There is more:

| Need | Call | Does |
|---|---|---|
| `enigma2.restart` | `dut.restart()` | Stops enigma2 in the usual way, so it saves its settings, starts it and waits until it is ready. [The other calls](pc.md#in-a-test) are the same too |
| `enigma2.restart` | `dut.wait_for_the_end()` | Waits until enigma2 stops, for an action that stops it |
| `files` | `dut.files()` | Returns what every file is: rights, owner and content. Two of these show what changed |
| `opkg` | `dut.run(["opkg", ...])` | The package manager of the image |
| `enigma2.python` | `dut.picture()`, [`screens`](screens.md) | The display as a PNG, and screens and keys |
| `pretend-tuner` | [`PretendTuner(dut)`](stream.md) | Searches, zaps, records and fills the EPG, from a stream |

The fixture `files` and the search for a crash work too, as in [Screens](screens.md).

So this checks that a package leaves nothing behind:

```python
@pytest.mark.dut("opkg", "files", impact="reversible")
def test_nothing_stays_behind(dut):
    dut.run(["opkg", "configure"], timeout=120)
    before = dut.files()
    dut.write("/tmp/example.ipk", Path("example.ipk").read_bytes())
    assert dut.run(["opkg", "install", "/tmp/example.ipk"], timeout=120).code == 0
    assert dut.run(["opkg", "remove", "example"], timeout=120).code == 0
    after = dut.files()
    changed = {path for path in before | after if before.get(path) != after.get(path)}
    assert {path for path in changed if not path.startswith("/var/volatile/")} == set()
```

An image finishes the packages it came with at its first start. `opkg configure`
does that here; without it, the first package you install gets the blame.
[`tests/image/real_packages.py`](../tests/image/real_packages.py) and
[`real_backup.py`](../tests/image/real_backup.py) are complete examples, with an
update from a feed of your own and with the backup of enigma2 itself.

## An update

`update` offers packages in a feed inside the container, lets the image update itself,
and returns what changed. The same goes in the report.

```python
from dvb_testfarm.feed import installed, repack, update


@pytest.mark.dut("opkg", "files", "enigma2.restart", impact="reversible")
def test_update(dut, screens):
    screens.wait_until_started()
    dut.restart()  # at its first start enigma2 makes files; they are not the update
    newer = repack(dut, "enigma2", installed(dut)["enigma2"] + ".1", {"/etc/example": "new\n"})
    found = update(dut, newer)
    dut.restart()
    assert list(found.packages) == ["enigma2"]
```

| Call | Does |
|---|---|
| `update(dut, "a.ipk", "b.ipk")` | Updates every package for which one of these is newer. Returns `packages`, `{name: (before, after)}`, and `files`, `{path: (before, after)}` |
| `repack(dut, name, version, {path: text})` | Makes a package of the files of an installed one, with another version and with your changes |
| `installed(dut)` | Returns `{name: version}` |

Nothing comes from the internet, and the feeds of the image are not asked. When opkg
refuses, the test fails with `UpdateError` and what opkg said.

## Only the files

```yaml
    settings: { file: ~/images/example_usb.zip, enigma2: false }
```

Then enigma2 does not start, and the image only needs a shell. So this also works for an
image with Python 2, with another program than enigma2, or with an enigma2 that does not
start here. `run`, `read`, `write`, `files` and the package manager work. Tests that need
enigma2 are skipped with the reason.

## Containers

Every test gets a new container, without network, extra rights or open ports.

The version, the commit of enigma2, the image, the version of Python and the
shell are in every result: `dut.version`, `dut.commit`, `dut.image`,
`dut.python` and `dut.shell`.

The commit is that of the package in the image. When the image does not tell something,
it says `?`.

## Another commit

```python
@pytest.mark.dut("enigma2.commit=825b2f3a12^")
```

At this place that means: the image, with **only the files that commit
825b2f3a12 changes** as they were before it. All other files stay those of the
image. So a [replay](pc.md) compares the image with and without one commit. The
log of the test lists the files. It must be a commit of the project that made the image:
say which one in `variant`, unless that is openATV. Only commits that
change nothing but Python work; with others there is no result. The older the commit,
the bigger the chance that its files do not fit the image. A control in the
replay shows that they do.

## What it cannot do

A container has the kernel of your computer. What needs the kernel, the drivers
or the hardware of the receiver is not there. A test that asks for it is skipped
with the reason. That goes for needs that start with `tuners`, `satellite`,
`kernel`, `drivers`, `hdmi` and `multiboot`. `pretend-tuner` is something else: that
is a stream, not a tuner.

- **The screen.** enigma2 wants a screen to draw on. A small library in the
  container ([`screen.c`](../docker/image/screen.c)) pretends that there is one, and
  `dut.picture()` shows what is on it, in the skin of the image. Where there would be
  video, it is black. The chip of a receiver scales and blends by itself, so small
  differences with a television are normal. The picture is taken when enigma2 has
  finished drawing, or after 15 seconds.
- **OpenGL ES.** An enigma2 that draws with it, such as that of OpenViX, wants the closed
  library of the graphics chip. Here Mesa draws, and
  [`window.c`](../docker/image/window.c) gives it a window. This is for Vu+ only. A fault
  of the real library does not show here.
- **The chip.** The only file of the drivers that is here is `/proc/stb/info/chipset`:
  OpenViX does not start without it.
- **Nothing is mounted**, and no service of the image runs, only enigma2. The
  start of the image itself is not tested.
- **Plugins that open a driver fail**, such as those for the front display or
  the remote control. In openATV 8.0 these are Mini TV and Enhanced Movie
  Center. That says nothing about the plugin.
- **Speed.** The programs are emulated. enigma2 starts in about 10 seconds.
  Measuring time or memory here is useless.
- **The settings.** The first-start wizard is off, and a small plugin
  (`DvbTestfarm`) passes on what `dut.python` asks.

## When it does not work

The log of enigma2 is with every test that failed. "Docker on this computer
cannot run programs" means that the emulation is missing, see above. A file that
cannot be read is not an image, or its download stopped halfway.
