# Looking for errors that nobody knows

A test for something that was repaired is a good place to start: what went wrong
once, often goes wrong in more places. These are the ways to look further, the most
promising first:

1. the same fault in another place: other screens, skins, languages;
2. the same fault in another variant: openATV, OpenPLi, OpenViX;
3. the edges of the repair: input that is empty, very long or strange;
4. the newest version: it may be broken again;
5. another model.

## A test on every variant

```sh
python -m dvb_testfarm.findings.variants replays/t01_saved_empty_setting.py \
    replays/t02_shutdown_menu_number_key.py \
    --dut-config devices.yaml --dut-impact=reversible
```

It runs every test on each variant for which `devices.yaml` has a device (see
[the pc](pc.md#variants-and-ways-of-drawing)) and ends with a table:

```
                                                 openatv 51a8886f39c9  openpli ed417212d92b  openvix 036fd16e641d
replays/t02_shutdown_menu_number_key.py::test_…  passed                passed                passed
```

Every device runs the first commit in its `builds`, so put the newest one there. A
commit that a test itself asks for is ignored. Variants differ: another name for a
screen makes a test fail too. Read the message before you call it an error.

## Every key on every screen

`Sweep` opens every screen that opens without more information, presses every key on
every kind of line, and goes on with the screens that this opens:

```python
from dvb_testfarm.findings.sweep import Sweep


@pytest.mark.dut("enigma2.python", impact="reversible")
def test_everywhere(dut):
    sweep = Sweep(dut)
    result = sweep.run(sweep.everything()["screens"], minutes=90)
    print(result.table())
```

- `Sweep(dut, late=1)` presses no keys. It leaves every screen at once, and lets the
  programs that the screen started answer a second later.
- `tests/findings/series_sweep.py` does both, with channels, recordings and a timer.
- It works on the pc and with an [image in a container](images.md), never on a receiver: it
  needs an enigma2 of its own that may crash.

**What it finds are candidates, not errors.** To go fast it catches errors, takes
screens away without asking, and opens screens in a way that a person cannot. Press
the same keys in an enigma2 that has just started, with [`screens`](screens.md).

## The edges of the input

`tests/findings/series_names.py` puts recordings with strange names in the list of
recordings. `tests/findings/series_cut_off.py` cuts every file with channels off at
every byte. Both work with `findings.variants`.

## When is it a finding?

Only when all of this is true:

- it was seen on the newest version, and at least twice in one place;
- our own environment is not the cause: no imitated screen, no missing driver, no
  file that a real image has, no other version of a tool than the image uses. An
  [image in a container](images.md) is a good second place;
- nobody reported it. Search the issues and the pull requests, closed ones too.

Write it down in a file, outside this repository:

```yaml
title: Crash when a key is pressed in an empty list
project: openatv
commit: 1111111111111111111111111111111111111111
state: confirmed
severity: crash in ordinary use
what: |
  enigma2 crashes when OK is pressed in the list while it is empty.
steps:
  - Open the list without having any recordings.
  - Press OK.
expected: Nothing happens.
crash: |
  IndexError: list index out of range
seen:
  enigma2 on a pc: 2 of 2
  the image of 1 January 2026 in a container: 2 of 2
not_tested: A receiver.
cause: keyOk() takes the first line without looking whether there is one.
proposal: Return at once when the list is empty.
diff: |
  @@ -7,2 +7,2 @@ def keyOk(self):
  -        self.open(self.list[0])
  +        if self.list:
  +            self.open(self.list[0])
searches:
  - query: "repo:openatv/enigma2 keyOk empty list, issues and pull requests"
    found: nothing about this
```

| Field | Holds |
|---|---|
| `state` | `candidate`, `confirmed`, or `dropped` with the reason in `dropped` |
| `severity` | `crash in ordinary use`, `crash on broken input`, `wrong result` or `blemish` |
| `project` | `openatv`, `openpli`, `openvix`, `openwebif` or `ofgwrite` |
| `also` | Other projects with the same fault, each with its newest commit |
| `seen` | Where, and in how many of how many rounds |
| `diff` | A small repair, for `git apply`. Try it first: the steps must fail without it and work with it |
| `not_tested` | What you did not try. Say it; it is part of an honest report |
| `found_by` | For yourself: which test found it |

```sh
python -m dvb_testfarm.findings finding.yaml --newest
```

This prints the text for an issue, in the form that these projects use. It prints
nothing if a rule is broken, if there is a newer version, or if it sees an address,
a home folder or a private word; `--words FILE` adds words of your own. At the end
it counts. **It never sends anything**: read the text, and post it yourself.

## Which tests belong to a change?

```sh
pytest $(python -m dvb_testfarm.select replays --repo ~/enigma2 --commit HEAD) \
    --dut-config devices.yaml
```

`select` prints the test files for the files that a commit changes, or for those
after `--files`. A test file says what it is about:

```python
COVERS = ["lib/python/Screens/Menu.py", "lib/dvb/db.*"]
```

- A file without `COVERS` is always chosen: too many tests cost time, too few hide
  an error.
- A change to the start or the base of enigma2 chooses everything.
- Translations and documentation choose nothing. Then it prints nothing, and
  `pytest` without files would run everything: check for that in a script.
- A name of a file is compared, not its content. A test about one screen does not
  notice that a change elsewhere reaches that screen; run everything now and then.
