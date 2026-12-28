# Compare

Three ways to look closer at a change: compare pictures to the pixel, press keys
with exact times between them, and search in which version a fault began.

## Pictures

This needs Pillow: `pip install Pillow`. In [your own repository](setup.md) add a line
`Pillow` to `requirements.txt` instead.

```python
from dvb_testfarm import imagediff

found = imagediff.compare(before, after, area=(0, 0, 1280, 100), ignore=[(1100, 20, 150, 40)])
assert not found, found
```

| Argument | Meaning |
|---|---|
| `before`, `after` | The bytes of two PNG or JPEG files of the same size, such as `dut.picture()` |
| `area` | Only look at this part: x, y, width, height |
| `ignore` | Parts to leave out, such as a clock |
| `tolerance` | How much a color or the transparency may differ, of 255. Default 0 |

The answer has `count`, `total`, `largest`, `part` and `picture`: the second
picture faded, with every pixel that differs in magenta. As a text it reads
`127 of 921600 pixels differ (0.01%), by at most 255 of 255, in an area of ...`.

`imagediff.show("the menu", before, after)` puts both pictures and the difference
next to each other in the [report](report.md).

### Before and after a commit

A [replay](pc.md#before-and-after-a-commit) runs a test twice. The fixture `both`
brings what the two saw together:

```python
def test_menu(screens, both):
    menu = screens.open("main menu")
    both.picture("the menu", menu.picture())
    both.measure("open the menu", [0.52, 0.49], "s")
```

- `picture` shows the picture before the commit, the one after it, and the
  difference. It returns the difference, or `None` in the version before. It takes
  `area`, `ignore` and `tolerance` as well.
- `measure` shows both measurements in one line, with the spread.
- They are in the report of the test after the commit. Without a replay you just
  get the picture.
- They need the outcome of the version before. So they show nothing extra when that
  test stopped earlier.

`replays/t22_alpha_test_gles.py` is an example.

## Keys with exact times

Some faults only show at a certain speed. `Screen.press` cannot do that: it waits
until the screen is ready. The fixture `keys` does not wait, and looks at nothing:

```python
@pytest.mark.dut("enigma2.python", impact="reversible")
def test_leave_quickly(screens, keys):
    screens.open("setup", key="Usage")
    keys.play("exit +120 exit +120 exit +500 green")
```

`+120` is the time in ms from one key to the next; `ok:long` holds a key down.
enigma2 keeps the time itself. If it is busy a key comes late, but the ones after
it do not move. `play` returns for every key when it had to come, when it came, and
which screen was open.

**The keys go to whatever is open**, so only use this where that can do no harm.

`rounds` repeats it, and counts:

```python
    keys.rounds(45, "exit +120 exit +500 green", prepare=open_the_settings)
```

`prepare` is called before every round. After a crash enigma2 starts again and the
next round follows. In the end the test fails with `crashed in 3 of 45 rounds`, the
sequence that did it and the first crash. Instead of one sequence you can give a
list; every round plays the next one.

**To repeat it**, copy the sequence from the steps in the report to `keys.play`. Of a
test that failed the report also has the command to run it again. The log `key presses`
has the times of the last round and of every round with a crash.

## In which version did it begin?

```sh
python -m dvb_testfarm.search 2801f1a328..102bb5737b replays/t01_saved_empty_setting.py \
    --dut-config replays/devices.yaml
```

The first commit is the older one. One of the two must pass and the other must
fail; it does not matter which. The search then tests a version halfway, and so on:
100 versions take about 7 steps. It says in which version the fault began or
disappeared.

- Only the main line counts. When a merge is found, search again in what it brought
  in.
- If only Python differs from a build that is there, a step takes seconds. Otherwise
  it takes minutes, and needs [`build: true`](pc.md#building-a-commit). What was
  built is kept, so after an interruption you can start again without losing much.
- A version without a result counts as neither. That is one that does not build, or
  one in which a [control](pc.md#before-and-after-a-commit) fails. If there are such
  versions around the change, the answer is the smallest range that is certain.
- Read the messages in the list at the end. A test can fail in an old version for
  another reason than the fault. A control helps.
- For a fault that does not always show, use enough rounds: one version that passes
  by luck sends the search the wrong way.

It works for commits of enigma2 on the [pc](pc.md). Every step is a run of its own,
so `--dut-report` only has the last one. Use `--dut-history` to keep all outcomes.
