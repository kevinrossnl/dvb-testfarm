# Test your own plugin

Your plugin, from your own repository, in the real enigma2, without a receiver.
You need [Python and Docker](pc.md#what-you-need).

## An example, from begin to end

The example is in [`examples/plugin`](../examples/plugin). It is a repository like
yours can be:

```
devices.yaml         where to test
src/__init__.py      the plugin itself
src/plugin.py
tests/test_room.py   the tests
```

**1. Say where the plugin is**, and where it belongs on a receiver, in `devices.yaml`:

```yaml
devices:
  desk:
    kind: pc
    settings:
      plugin: src
      plugin_at: Extensions/Room
```

**2. Write a test.** `dut.python` runs code inside enigma2, next to your plugin.
[`screens`](screens.md) opens a screen, presses keys and reads:

```python
import pytest

from dvb_testfarm.screens import Description

pytestmark = pytest.mark.dut("plugin", "enigma2.python", impact="safe")

ROOM = Description(
    "room",
    shows="MessageBox",
    opens="from Plugins.Extensions.Room.plugin import main\nmain(session)",
)


def test_words(dut):
    found = dut.python(
        "from Plugins.Extensions.Room.plugin import in_words\n"
        "result = [in_words(512), in_words(1024)]"
    )
    assert found == ["512 MB", "1.0 GB"]


def test_message(screens):
    message = screens.open(ROOM)
    assert "Free: " in str(message.read().texts)
```

**3. Run it**, in the folder with `devices.yaml`:

```sh
pytest
```

The first time this builds enigma2, which takes minutes. After that, a change in your
plugin is tested in seconds: every test gets the files as they are now. There is
nothing to build or to install.

## The settings

| Setting | Meaning |
|---|---|
| `plugin` | The folder with your plugin, or a package (`.ipk`). A path that does not start with `/` or `~` begins where you start pytest |
| `plugin_at` | Only for a folder with `plugin.py`: where it belongs, such as `Extensions/Example` or `SystemPlugins/Example` |

There are three forms:

| What you have | Write |
|---|---|
| A folder with `plugin.py` | `plugin: src` and `plugin_at: Extensions/Example` |
| A folder that looks like the receiver, with `usr/lib/enigma2/...` | `plugin: .`; its folders `usr` and `etc` are used |
| A package | `plugin: out/example.ipk` |

The settings are the same for the kinds `pc` and `image`. So this adds
[the image of a receiver](images.md), with the Python and the packages that your users have:

```yaml
  my-image:
    kind: image
    impact: reversible
    settings:
      file: ~/images/example_usb.zip
      plugin: src
      plugin_at: Extensions/Room
```

`pytest --dut=my-image` runs the same tests there.

## Before and after a commit

Does your test notice what you repaired? This runs it with the plugin before a commit
of **your** repository, and with the plugin after it. enigma2 stays the same:

```sh
python -m dvb_testfarm.replay plugin.commit=14d72bec tests/test_room.py
```

```
                                before                  after
tests/test_room.py::test_words  failed at 5d5cb5a8e0f1  passed at 14d72bec90aa
```

The tests are those that you have now. Only the plugin comes from the commit, and only
the files that are in git. [More about replays](pc.md#before-and-after-a-commit).
A test can also ask for one commit itself: `@pytest.mark.dut("plugin.commit=14d72bec")`.

## Good to know

- Every test on such a device has the plugin. The need `plugin` skips a test on a device
  without it.
- The commit is in every result, as `dut.plugin.commit`. `+changes` behind it means that
  there were changes in the folder that are not in git.
- **The files are copied, not installed.** The scripts of a package do not run, and what
  it depends on is not installed; the log of a test that failed names both. To test the
  installation itself, use `opkg` [in the image](images.md#in-a-test).
- If enigma2 cannot load your plugin, it starts without it. The reason is in the log of
  enigma2, which comes with every test that failed.
- Files that git leaves out, such as compiled translations, are used too, but not at a
  commit. Names that start with a dot and `__pycache__` are never used.
- A package with only compiled Python works only with the version of Python it was made
  for. The place `pc` has 3.13.
- A receiver gets nothing: install your plugin there yourself, and add `plugin: true` to
  its `properties`.
- In CI, fetch the whole history if you want a commit (`fetch-depth: 0` on GitHub).
