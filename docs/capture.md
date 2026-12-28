# Real pictures

A screenshot shows what enigma2 thinks that it draws. It does not show whether
anything leaves the receiver. The module `capture` looks at the HDMI signal itself,
through a KVM or another device that gives pictures of it.

- `capture` says whether there is a picture, whether it moves, and whether it is the
  same as the screenshot.
- `hdmiswitch` chooses which receiver is seen, when several share one source.

Both are off until your `conftest.py` turns them on. They need Pillow, see
[Compare](compare.md#pictures).

```python
import os

import pytest
from dvb_testfarm.modules.capture import HttpSource
from dvb_testfarm.secrets import Secret

pytest_plugins = ["dvb_testfarm.modules.capture"]


@pytest.fixture(scope="session")
def capture_source():
    password = Secret("KVM_PASSWORD", os.environ["KVM_PASSWORD"])
    return HttpSource("https://kvm.example.com/snapshot", "viewer", password)
```

Without the fixture `capture_source` a test that uses `capture` is skipped, with the
reason. It does not take a device for that.

## In a test

```python
@pytest.mark.dut("receiver", impact="safe", actions=["capture"])
def test_there_is_a_picture(dut, capture):
    capture.wait_for("picture")
    seen = capture.watch(seconds=10)
    assert seen.state == "moving", seen
```

| Call | Does |
|---|---|
| `capture.look()` | Takes one picture and says what it shows |
| `capture.watch(seconds=6, every=0.5)` | Takes pictures for some time, at least three, and says what they show together |
| `capture.wait_for("picture", timeout=20)` | Waits until one picture shows this; also `"no signal"`, `"black"` and so on |
| `capture.wait_for_motion(timeout=20)` | Waits until something moves |
| `capture.compare(screenshot, areas)` | Compares with a screenshot, see [below](#compare-with-a-screenshot) |
| `capture.take()` | Returns the picture itself, as a `Shot` with `data`, `size` and `time` |

`area` is the only part to look at, and `ignore` a list of parts in which motion does
not count, such as a clock. Both are x, y, width, height in pixels of the real picture.

**A picture does not prove whose it is.** The source may look at another receiver, or
repeat an old picture. Change something yourself and see it change: open a menu, and
compare.

## What it sees

| State | When |
|---|---|
| `no signal` | The source says so, or shows its own picture for that |
| `black` | The tiles differ by no more than 12, and none is brighter than 30 |
| `one color` | The same, but brighter: a blue or green screen |
| `noise` | Even the calmest fifth of the tiles has a roughness of 20 or more |
| `blocks` | At 1% or more of the places where blocks meet there is an edge, and 4 times as many as elsewhere |
| `frozen` | It changed at least 3 times, and then not for 5 seconds |
| `still` | Nothing changed |
| `moving` | Something changed |
| `picture` | Only of one picture: there is something in it |

All levels are of 255. The first five are faults of one picture; `watch` gives the first
of these that it saw in any picture, and its text says in how many. If you expect one,
such as black after zapping, call `wait_for` first.

How it gets there:

- **Tiles.** A picture is divided into 240x135 tiles, of 8x8 pixels in 1920x1080, and
  every tile is averaged. Noise and compression disappear in that; a letter does not.
- **Black.** Video uses 16 for black, and a source may pass that on. So 30 is black, if
  the picture is even. A dark scene is not even.
- **Roughness** is how much a pixel differs from its neighbours. Every normal picture has
  calm parts. In noise there are none.
- **Blocks.** Video is decoded in blocks of 16x16 pixels. When data is missing, edges
  appear where these meet, across *and* down. It looks for them as if the video was
  1920x1080, 1280x720 or 720x576, enlarged to the whole picture.
- **Motion.** A tile changed when it differs by more than 12, and two changed tiles are
  motion. Slow motion adds up. A change of brightness of the whole picture is not
  motion.

What it cannot see:

- **`still` or `frozen`?** A menu and a film that hangs look the same. It only says
  `frozen` when it saw motion first. If something has to move, ask for `moving`.
- **A bad picture for a moment**, between two pictures of the source.
- **Little damage:** blocks in less than about 2% of the picture, or single wrong pixels.
- **Blocks in video with bars** beside it, or of another size than those three.
- **No signal**, when the source shows something of its own and you did not tell. Give
  it that picture in `no_signal_pictures`.

The limits are at the top of `modules/capture.py`. `tests/capture` has pictures on both
sides of every limit, also with noise, compression and changing brightness. They were
made for those tests. **No real source has been tried yet.**

## Compare with a screenshot

```python
AREAS = {"title": (60, 40, 600, 60), "list": (60, 120, 700, 540)}

found = capture.compare(screenshot, AREAS)
assert not found, found
```

`screenshot` is the bytes of a PNG or JPEG of enigma2. The areas are in pixels of *the
screenshot*; without them everything is compared. Take a screen that stands still, and
leave out a clock and moving video: the two pictures are not of the same moment.

- **Size.** The real picture is made as large as the screenshot, and both are divided
  into tiles. An area differs when 3 tiles or more differ by more than 32. One
  digit is enough for that.
- **Color.** A source can show 16-235 as 0-255, or be somewhat darker. That is measured
  over the whole picture and corrected, up to 20% contrast or 30 levels. The answer says
  what it was in `colors`. More than that is not corrected, so it shows as a difference.
  So does HDR that is shown as if it were not.
- **Border.** Measure once where the screenshot is in the real picture, with a menu that
  you know is right, and use that:

  ```python
  capture.fit = find_fit(capture.take().data, screenshot)
  ```

  It finds a border up to 10% at every side, inside or outside, and raises `ValueError`
  when the pictures do not show the same.

`found.different` has the names of the areas that differ and `found.areas` the numbers.
`found.picture` is a small PNG with the differences marked. It shows the real picture
too, so keep it private.

This is a rougher look than `imagediff` in [Compare](compare.md): two screenshots can be
compared to the pixel, a picture that went over a cable cannot.

## Real pictures are private

They show what is on tv in somebody's home, and maybe a name or a message.

- **Never in a report**, not in the public one and not in your own: a report stays as
  long as you keep it. The report says what was seen, and in which file that is.
  That name has only the time and a random number.
- **In a private folder**, `~/.local/state/dvb-testfarm/captures`, that only you can read.
  A folder in a git repository is refused.
- **Deleted after 24 hours.** For another time or folder:

  ```python
  @pytest.fixture(scope="session")
  def capture_store():
      return Store("/srv/private/captures", keep_hours=2)
  ```

  With `keep_hours=0` nothing is ever written.
- **Not every picture is kept:** of `watch` the first of every fault, or the last when all
  is well; of the other calls the last.

Pictures can only be deleted while something runs. That happens before and after every
test with `capture`. To be sure of the time, also run this every hour, with cron for
example:

```sh
python -m dvb_testfarm.modules.capture clean
```

`--folder` and `--keep-hours` go before `clean`, if yours are different. Do not hand a
real picture to `evidence.picture` or `imagediff.show`: then it is in your report.

## Connect a source

`HttpSource` fetches one picture at a time from an address that answers with a JPEG or a
PNG. Many KVMs have one. A stream (MJPEG, H.264) does not work.

| Argument | Meaning |
|---|---|
| `url` | Without a login in it |
| `user`, `password` | For basic authentication; the password is a `Secret` |
| `headers` | Such as `{"X-Key": Secret(...)}` |
| `ca_file` | The certificate of the source, when it made that itself. Certificates are always checked |
| `no_signal_codes` | The HTTP codes with which it says that there is no signal |
| `no_signal_pictures` | The pictures that it shows when there is no signal, as bytes |

Only fill in the last two after you saw it with the cable pulled out. A source that does
not answer gives *no result*, and never `no signal`.

For another device, extend `Source`:

```python
class MySource(Source):
    def fetch(self):
        """Return the bytes of a PNG or JPEG, or None when there is no signal."""
```

Raise `NoResult(Reason.CONNECTION, ...)` when it cannot be reached. `open` and `close`
are there too. To try a test without hardware, use `PretendSource([picture, None])`, or
`PretendSource(dut.picture)` on the [pc](pc.md).

To forbid it for a device, add `capture` to `forbidden` in `devices.yaml`.

## Choose a receiver with an HDMI switch

```python
from dvb_testfarm.modules.hdmiswitch import HdmiSwitch

pytest_plugins = ["dvb_testfarm.modules.capture", "dvb_testfarm.modules.hdmiswitch"]


class MySwitch(HdmiSwitch):
    inputs = 4

    def select(self, number):
        """Choose this input; 1 is the first."""

    def selected(self):
        """Return the input that is chosen now, or None if the switch cannot tell."""


@pytest.fixture(scope="session")
def hdmi_switch():
    return MySwitch()
```

`hdmi.select(2)` in a test chooses an input and checks that the switch did it. After the
test the old input is chosen again; that is not possible with a switch that cannot tell
which one it was. Use `capture.wait_for("picture")` after it, because a source needs some
time. `PretendHdmiSwitch` only remembers what you chose. To forbid it for a device, add
`hdmi-switch` to `forbidden`.

## Try a new source

Do this before you trust it. Connect a receiver that nobody is watching.
`URL` is the address of one picture. For a login add `--user NAME` and put the password
in the variable `CAPTURE_PASSWORD`; for a certificate of its own add `--ca-file FILE`.

| Question | Do | You must see |
|---|---|---|
| 1. Does it give single pictures? | `python -m dvb_testfarm.modules.capture try URL` | `pictures: 5`, `type: image/jpeg` or `image/png`, and `first: picture` |
| 2. Which size? | The same, with the receiver at 720p, 1080i, 1080p and 2160p | `size:` is that of the receiver, or always the same: then it scales |
| 3. How fast? | Play a film: `... try URL --count 50 --every 0` | `50 different`. Fewer: it repeats pictures. Pictures divided by seconds is the speed |
| 4. Does it see motion? | A film, and then a menu without a clock: `... try URL --count 10` | `together: moving`, and then `together: still` |
| 5. Black? | A black picture, such as a radio channel without a background | `first: black`. A higher `brightest tile` than 30 needs another limit |
| 6. No signal? | Pull out the HDMI cable at the receiver | An error with a code, `no signal`, or a picture of its own. Fill in `no_signal_codes` or `no_signal_pictures`, and try again: `first: no signal` |
| 7. Is that the same in standby? | Put the receiver in standby, and then in deep standby | Write down what each of the two gives |
| 8. The same as the screenshot? | A menu: `... compare URL screenshot.png` | `all: the same`, `no border` and `as sent`. Otherwise copy the line `use: Fit(...)` |
| 9. Does it see a difference? | Move to another line and compare with the *old* screenshot | `all: different` |
| 10. HDR? | A film in HDR, and compare the menu on top of it | As in 8. Pale or dark colors mean that it does not convert HDR |
| 11. Sound? | Look for a second address with sound in its manual | This module does not listen. Write down whether there is one, and in which form |
| 12. Does it stay alive? | `... try URL --count 600 --every 1` | No error, and `time for one` stays about the same |

A screenshot for 8 and 9, on a receiver with `grab`: `ssh RECEIVER 'grab -d -p -q -s' > screenshot.png`.
