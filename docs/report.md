# The report

## Hand over evidence

A test, or a place, hands evidence to the report with one call. It belongs to
the test that runs at that moment, from its first fixture to the last step after
it.

```python
from dvb_testfarm.report import evidence

evidence.step("open the menu and press 5")
evidence.picture("the menu", png)
evidence.pictures("the menu", {"before": png, "after": png, "difference": png})
evidence.log("crash", text)
evidence.compare("settings", before=text, after=text)
evidence.measure("open the menu", before=[0.52, 0.49], after=[0.11, 0.12], unit="s")
```

| Call | In the report |
|---|---|
| `step` | A step that a person can do by hand, in the steps to repeat a failure |
| `picture`, `pictures` | A picture, or some next to each other; the bytes of a PNG or a JPEG |
| `log` | A log, with the lines that matter in front |
| `compare` | The lines that differ between two texts |
| `measure` | Before, after, the difference and the spread |

- A place calls the same functions, in the method that a test calls or in
  `logs`. The texts that a place returns from `logs` are in the report already.
- Of more than 50 steps the report shows the last 50, and how many came before.
- Without a report nothing is kept. You do not have to ask first.
- When a test is repeated, only the evidence of the last attempt is kept.
- Registered secrets become `***`, also in names. Of a picture only the pixels
  are kept, not the texts that a file can hold. Nobody checks what is *visible*
  in a picture: do not take one of a screen with a password.

## Make a report

```sh
pytest --dut-report=out
```

| Option | Meaning |
|---|---|
| `--dut-report FOLDER` | Write the three files below; earlier ones are replaced |
| `--dut-history FILE` | Add the outcomes to this file, and count over all rounds in it |
| `--dut-known FILE` | The list of [known deviations](#known-deviations) |
| `--dut-logcheck WHAT` | A new error in these logs makes the round fail, see [logs](logcheck.md) |

To always use them, put them in `addopts` in the configuration of pytest. The
paths start at the folder in which you start pytest.

| File | What it is |
|---|---|
| `report.html` | Everything, for yourself. One file; it opens without internet |
| `public.html` | The same round without private things |
| `statement.md` | A short text for a pull request: tested on, not tested on, and why |

Tests without a device are in the report too. With pytest-xdist the report has
their outcomes, but not the evidence they hand over.

`report.html` starts with what needs attention: new failures and tests without a
result. Every failure has a text to paste in a bug report: on what it was
tested, the steps, the command to run it again, what went wrong and the lines of
the logs that matter. The whole logs are below it. To share such a text, copy it
from `public.html`.

The command never repeats `--dut-allow-in-use`: whoever runs it has to agree
again.

## Known deviations

A failure that is described somewhere does not have to make every round red.
Put it in a YAML file:

```yaml
- test: "*::test_menu"
  message: "KeyError: 'name'*"
  reference: https://github.com/example/project/issues/12
```

| Field | Meaning |
|---|---|
| `test` | The name of the test, as pytest shows it |
| `message` | What goes wrong |
| `reference` | Where it is described |
| `kind`, `model`, `image` | Only at such a place; may be left out |

A `*` fits anything. All fields that are there must fit. Another message in the
same test, or a second failure while cleaning up, is new. So is a test without a
result.

The outcome stays `failed`, also in the JUnit XML. When nothing else went wrong,
pytest ends with exit status 0. It also says when a deviation is gone, so that
you can remove it from the list. The report proposes an entry for every new
failure; you decide whether to use it.

## Counting

With `--dut-history`, every round adds one line of JSON per test. The report
then says, for example, `failed in 3 of 45 rounds`. Only rounds in which the
test passed or failed count. If there were more versions, this version is also
counted by itself.

The report also lists the last result at every place that this round did not
test, with its date. It says so when another version was tested since.

The file holds the names of your tests and models. Keep it private.

## Measurements

`measure` takes one or more values from before a change, and from after it. The
report shows the middle value of each (the median), the difference, and the
lowest and highest value. If the values before and after overlap, or if there
is only one, it says that the difference can be chance.

`Timing` does the measuring for you: [how long something takes](perf.md).

## What is public

`public.html` and `statement.md` have the outcomes, tests, models, images,
versions, steps, measurements, messages and the lines of the logs that matter.
With `--dut-logcheck` the errors in the logs are there too, without the names of
the devices and containers. They never have pictures, whole logs, comparisons, remarks, tracebacks or
printed output; the report says what was left out.

In what remains, these become `***`:

- addresses, e-mail addresses, logins, keys and links;
- the names and addresses of your devices, their `owner` and `private_words`;
- the name of this computer, your login name and your folders.

The reference of a known deviation is shown only when it is a page on GitHub,
GitLab or Codeberg. Of a test without a result only the reason is shown, not who
was using the device.

**Read it before you share it.** A program cannot know that a word is the name
of somebody. Add such words to `private_words`.
