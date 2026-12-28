# The matrix

What was tested, on which image and which hardware, and when. One look shows
what fails, what was never tested, and what was tested too long ago.

Rounds hand over their results with [`--dut-history`](report.md#counting). One
command makes the matrix from that file:

```sh
pytest --dut-history=results/history
python -m dvb_testfarm.report.matrix results/history --define matrix.yaml
```

It writes `testing-matrix.json`, for programs, and `testing-matrix.md`, the same
as a table. It publishes nothing.

| Option | Meaning |
|---|---|
| `--define FILE` | [What the matrix has](#say-what-the-matrix-has) |
| `--out FILE` | Where the JSON goes; the table goes next to it, as `.md` |
| `--day YYYY-MM-DD` | The matrix as it was on that day; without it: today, in UTC |
| `--dut-config FILE` | Your devices, to [keep them out](#what-becomes-public); without it: `devices.yaml`, if it is in this folder |

## Say what the matrix has

```yaml
old_after: 90   # days

functions:
  - name: Menu
    tests: ["*::test_menu*"]
  - name: Search for channels
    tests: ["*::test_search*", "*::test_scan*"]
    without: ["*::test_search_by_name"]

images:
  - {name: openATV 7.6, image: "openATV 7.6*"}
  - {name: enigma2 on the pc, image: ""}

hardware:
  - {name: Vu+ Solo 4K, kind: "*receiver", model: Vu+ Solo 4K}
  - {name: image in a container, kind: image}
  - {name: pc, kind: pc}
```

| Field | Meaning |
|---|---|
| `name` | What the matrix shows |
| `tests` | The tests of this function, as pytest shows them |
| `without` | Tests that do not count, such as one that no longer exists; may be left out |
| `image` | The image, as the report shows it; `""` is a place without an image |
| `kind`, `model` | Those of the device in `devices.yaml`; `model` may be left out |

A `*` fits anything. A test can belong to more than one function. Of the images
and of the hardware the first entry that fits counts.

`kind` is required, because a [model that is imitated](compat.md) on the pc is
not that hardware.

The command lists the tests, images and hardware that have a result but are not
in the definition.

## What a cell says

```json
{
  "format": "dvb-testfarm-matrix",
  "version": 1,
  "made": "2026-03-01",
  "old_after": 90,
  "functions": ["Menu", "Search for channels"],
  "images": ["openATV 7.6", "enigma2 on the pc"],
  "hardware": ["Vu+ Solo 4K", "image in a container", "pc"],
  "cells": [
    {
      "function": "Menu",
      "image": "openATV 7.6",
      "hardware": "Vu+ Solo 4K",
      "outcome": "passed",
      "date": "2026-02-20",
      "old": false
    }
  ]
}
```

- Of every test the last round in which it passed or failed counts.
- The cell is `failed` when one of its tests failed, also when that is a
  [known deviation](report.md#known-deviations). Otherwise it is `passed`.
- `date` is that of the oldest result behind the outcome. So a function with ten
  tests does not look new because one of them ran today.
- `old` is true after more than `old_after` days. The table then says **OLD**.
  It looks at the date only, not at the version that was tested.
- Without a cell there is no result. A test that was skipped, or that had no
  result, changes nothing.

## Make it again

The history and the definition are all there is. Keep both in your private
repository, not in a temporary folder or in an artifact that expires. The same
files and the same `--day` give the same matrix, to the byte.

You may give more than one history, for example of two computers.

## What becomes public

The history is private: it names your tests, and holds what your devices say
about themselves. The matrix has only the names in the definition, the outcome
and the date. It never has a version, a message or the name of a test or device.

The command refuses a name in the definition that holds an address, an e-mail
address, or a private word: what [the report](report.md#what-is-public) hides
too. It knows the names of your devices only when it can read `devices.yaml`.

**Read it before you share it.** The command cannot know that a word is the name
of a room. Add such words to `private_words`. What it prints on the screen is
not for the public.
