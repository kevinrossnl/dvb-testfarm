# Screens

Open a screen by its name, press keys, read what it says, take a picture. The
answers come from enigma2 itself, not from recognising pixels.

```python
import pytest

pytestmark = pytest.mark.dut("enigma2.python", impact="safe")


def test_main_menu(screens):
    menu = screens.open("main menu")
    first = menu.read().selected

    menu.press("down")

    assert menu.read().selected != first
```

`screens` is a fixture. It uses the `dut` of the same test, so a test can have
both, and the marks are those of `dut`.

## Open and press

| Call | Does |
|---|---|
| `screens.open("main menu")` | Opens a screen by the name of its description, and returns it |
| `screens.open("setup", key="Usage")` | The same, with the arguments that this description knows |
| `screens.current()` | Returns whatever screen is open now |
| `screens.main()` | Waits until the picture is open and stays open for 3 seconds (`quiet=3`), and returns it. enigma2 without channels opens their list by itself, and then the main menu; both are closed |
| `screens.wait_for("message", timeout=10)` | Waits until this screen is open, and returns it |
| `screen.press("down", "ok")` | Presses keys, one after the other |
| `screen.press("ok", opens="message")` | Presses, waits for the screen this opens, and returns that one |
| `screen.press("down", "down", at_once=True)` | Presses them in one step. That is faster, but enigma2 does nothing else between two keys, such as drawing or a timer |
| `screen.press("power", long=True)` | Holds the key down |
| `screen.type("Name 1")` | Types a text or a number, as on a keyboard, where the cursor is: on the virtual keyboard and in a setting. If a letter is not taken, the test fails |
| `screen.close()` | Presses EXIT and waits until the screen is gone |

A key is a name from `keyids.py` of enigma2 without `KEY_`, in small letters:
`ok`, `exit`, `menu`, `red`, `up`, `channelup`, `5`.

**A key only goes through when the expected screen is open.** The check and the
key are one step inside enigma2, so nothing can come between them. If another
screen is open, the test stops:

```
WrongScreen: cannot press DOWN: expected 'main menu' (Menu), but MessageBox 'Question' is open: "Restart now?"
```

A screen that you got from `open`, `press`, `current` or `wait_for` is that one
screen. After it is closed, another screen of the same kind is not the expected
one.

## Read

`screen.read()` returns what is on the screen now:

| Field | Holds |
|---|---|
| `name` | The class of the screen in enigma2, such as `Menu` |
| `title` | The title |
| `texts` | `{name of the part: text}`, only parts that have a text |
| `selected` | The text of the chosen line, or `None` without a list |
| `line` | All texts of the chosen line, such as a setting and its value |
| `row`, `rows` | The number of the chosen line, from 0, and how many there are |
| `cut_off` | Texts that do not fit, with `name`, `text`, `needs` and `has` (width, height) |

`cut_off` looks at labels, not at the lines of a list. A line that is a few
pixels too high does not count; half a line does.

It raises `WrongScreen` too when the screen is no longer open. A text that comes
later needs `wait_until`, as always.

`screen.lines()` returns the whole list, also what you have to scroll to. Every line has
`texts`, and for a setting also `text`, `value` and `help`, the explanation that enigma2 shows
below the list:

```python
def test_every_setting_is_explained(screens):
    lines = screens.open("setup", key="Usage").lines()
    assert [line.text for line in lines if line.value is not None and not line.help] == []
```

Some windows show without getting the keys, such as a message in a corner. A plugin makes them
with `instantiateDialog`. `screens.window("NameOfTheClass")` waits until one shows, and returns
the same fields, with `cut_off`. `screens.windows()` returns those that show now.

`screen.picture()` returns a PNG of the whole display. `screen.picture("the
menu")` also puts it in the report. When a test with `screens` fails, a picture
of that moment goes in [the report](report.md) by itself.

## Describe a screen

Every screen is described once. If it changes in enigma2, one description
changes and not every test:

```python
from dvb_testfarm.screens import Description

MINE = Description(
    "my plugin",  # how tests call it
    shows="MyPluginMain",  # the class in enigma2; several: ("New", "Old")
    opens="from Plugins.Extensions.MyPlugin.plugin import MyPluginMain\nsession.open(MyPluginMain)",
)


def test_it(screens):
    screens.describe(MINE)
    screens.open("my plugin")
```

- `opens` is Python that runs inside enigma2, with `session` and the `arguments`
  of the call as a dictionary. Without it a test can only wait for the screen.
- `when` is an expression with `dialog`, for a class that shows several screens:
  `when="dialog.menuID == 'mainmenu'"`.

The names that are there already: see `src/dvb_testfarm/screens/descriptions.py`. They work
in openATV, OpenPLi and OpenViX, except `sleep timer`, which OpenViX does not have.

## Skins and languages

| Call | Does |
|---|---|
| `screens.skins()`, `screens.languages()` | What this enigma2 has |
| `screens.use(skin="MetrixHD/skin.xml", language="ar_AE")` | Starts enigma2 again with them |
| `screens.use(settings={"config.usage.setup_level": "expert"})` | The same for any setting |

With `pytest.mark.parametrize` every combination gets its own outcome.
`tests/screens/series.py` is an example, with 10 screens, 2 skins and 3
languages:

```sh
pytest tests/screens/series.py --dut-config replays/devices.yaml --dut-impact=reversible
```

`use` fails when enigma2 did not take the skin or the language, because enigma2
itself falls back to another one without a word.

## Broken input

The fixture `files` prepares files and puts everything back after the test, also
when the test fails. It checks that they are the same as before; if not, the
outcome is `no result`.

| Call | Does |
|---|---|
| `files.put(path, b"...")` | Writes a file; folders that are missing are made |
| `files.cut(path, keep=100)` | Keeps the first 100 bytes |
| `files.damage(path)` | Replaces bytes in the middle by bytes that are no text |
| `files.remove(path)` | Takes a file or folder away |
| `files.settings(path, {"config.a": 1})` | Changes lines of a settings file, and keeps the others |

`cut` and `damage` always start from the real file, not from an earlier change. `settings`
starts from the file as it is now, so with what enigma2 saved in the meantime. `screens.use`
does that too: a second call keeps what the first one changed.
A path may be bytes, for a name that is not UTF-8. enigma2 reads most files when
it starts, and may write them when it stops, so prepare them while it is off:

```python
with screens.stopped():
    files.cut("/etc/enigma2/lamedb", keep=100)
# enigma2 has started again here
```

Say at least `impact="reversible"`; without that a receiver refuses.

## Crashes

A crash of enigma2 is an `Enigma2Crash`, with the error, the place in the code
and the traceback. It comes from the crash log that enigma2 writes.

- Every call of `screens` looks for a new crash log and raises the crash.
- After every test with a `dut`, also one without `screens`, there is another
  look. A crash the test did not notice makes that test fail, and not the next.
- A crash that the test expects is no failure:
  `with pytest.raises(Enigma2Crash): ...`.

```python
from dvb_testfarm.crash import Enigma2Crash
```

After a crash in Python enigma2 shows a blue screen for ten seconds and goes on.

## For somebody who makes a place

Screens work at every place that has these. A test asks for them with the need
`enigma2.python`:

| Method or attribute | Must do |
|---|---|
| `python(source, timeout=60)` | Run Python inside enigma2, as [on the pc](pc.md#in-a-test) |
| `picture()` | Return the display as a PNG |
| `stop_enigma2()`, `start_enigma2()` | Stop without saving the settings; start |
| `crash_folders` | Where this enigma2 puts its crash logs |

At a place with `receiver = True`, crash logs from before the test do not count,
enigma2 is started again after files were put back, and the key MUTE is refused.
