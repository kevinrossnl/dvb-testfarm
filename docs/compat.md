# Models, and a set of tests for any device

- [Run the set on your own device](#run-the-set) and send one file with the outcome.
- [Choose a comparable model](#choose-a-comparable-model) when you do not have the one you need.
- [Describe a model](#describe-a-model) in one file, without code.
- [Connect your own device](#connect-your-own-device) to its model, in your private `devices.yaml`.
- [Imitate a model](#imitate-a-model) on the pc: an experiment.

## Run the set

Describe your device in `devices.yaml` first; [First run](first-run.md) shows how. Then:

```sh
python -m dvb_testfarm.compat test-receiver
```

This works for a receiver, for [enigma2 on the pc](pc.md) and for the image of a receiver in a
container. The set only looks. On a receiver dvb-testfarm compares everything before and after
each test, as [always](receiver.md#before-and-after). It takes a few minutes there.

| Test | What it checks |
|---|---|
| `test_enigma2_runs` | enigma2 is running |
| `test_model` | The image is for the model that `devices.yaml` names |
| `test_description` | The image says the same about the model as the file in `models`. Skipped for a model without a file |
| `test_menus` | The files with the menus and the keys can be read |
| `test_python` | The Python of enigma2 has the modules that enigma2 imports |
| `test_drivers` | The drivers offer a picture and a demultiplexer |
| `test_tuners` | The drivers offer at least one tuner |
| `test_picture` | The drivers know which picture they send to the television |

The last three need a receiver, and are skipped elsewhere.

The outcome is one file, `compat.html`, in the current folder. It is the
[public version](report.md#what-is-public) of the report, with what the tests found out:
the model, the chip, the kernel, the kinds of tuners, the version of Python. It has no
addresses, names, channels or settings. **Read it before you send it to somebody.**

| Option | Meaning |
|---|---|
| `--result FILE` | Another file than `compat.html` |
| `--dut-config FILE` | Another file than `devices.yaml` in the current folder |
| `--dut-report FOLDER` | Also keep the private report, with the whole logs |

Other [options](configuration.md#on-the-command-line) go to pytest. A receiver that somebody
uses also takes `--dut-allow-in-use NAME`. The exit status is 0 when no test failed.

## Choose a comparable model

Give your device the name of its model, as enigma2 calls it:

```yaml
devices:
  test-receiver:
    kind: receiver
    model: vusolo4k
```

If the folder `models` has a file with that name, a test can ask for every fact in it, with
`model.` in front:

```python
@pytest.mark.dut("model.ci", "model.chip=bcm7376", impact="safe")
```

`model.family` holds the comparable models: those with the same chip *and* the same package
with drivers. This runs on the Mut@nt HD51 if you have one, and otherwise on a model of its
family:

```python
@pytest.mark.dut("model.family=mutant51", prefer=["model=mutant51"], impact="safe")
```

On the command line that is `--dut-need model.family=mutant51`. The report always names the
model that was really used. To see all models and their families:

```sh
python -m dvb_testfarm.compat --models
```

The same brand is no family. The Vu+ models with 4K each have their own package with drivers,
so no model is known that is comparable to the Vu+ Solo 4K. If the chip is enough for your
test, ask for `model.chip`.

What belongs to *your* device, such as the cards in it, goes in `properties` in
`devices.yaml`. That also wins when it says something else than the file of the model.

## Describe a model

Add one file to `models`. Its name is what enigma2 calls the model: `machinebuild` in
`/usr/lib/enigma.info` on the receiver.

```yaml
title: Example 4K

sources:
  machine: https://github.com/example/project/blob/0123456789abcdef0123456789abcdef01234567/machine.conf

facts:
  chip: {value: bcm7376, source: machine}
  drivers: {value: example-dvb-modules, source: machine}
  tuner.kinds: {value: [satellite, cable], source: machine}
  diseqc: {value: ["1.0", "1.1"], source: machine}
  multiboot: {value: kexec, source: machine}
  multiboot.slots: {value: 3, source: machine}
  power.deep-standby: {value: true, source: machine}
  power.wake-on-lan: unknown
```

- Every fact names its source: a page at a commit, so that it still says the same later.
- Do not guess. `unknown` is a fine value; the model is then not comparable to others if it is
  the chip or the drivers.
- Compare sources. The configuration of the Vu+ Ultimo 4K gives it the chip of the Solo 4K, but
  its kernel is built for another one. So its chip is `unknown`.
- Only facts that hold for every device of this model. Never an address, a serial number, or
  the cards in yours.
- `chip` and `drivers` are required. For the other names, look at `models/vusolo4k.yaml`.
- `start_files` are the files that choose an image. Only the imitation uses them.

These facts have a fixed form, so that a test can ask any model for them. Another value stops
the run, with the name of the file and the fact:

| Fact | Value | Meaning |
|---|---|---|
| `tuner.kinds` | A list of `satellite`, `cable` and `antenna` | The kinds of tuners that it can have. A kind that is not in the list was not found in a source; it can exist |
| `multiboot.slots` | A number | How many images it can hold without extra storage, besides the one for recovery |
| `diseqc` | A list of `"1.0"`, `"1.1"`, `"1.2"` and `usals` | What its software can send through a satellite tuner. The quotes are needed |
| `power.deep-standby` | `true` or `false` | It can switch itself off |
| `power.wake-on-lan` | `true` or `false` | The network can wake it up |

`multiboot` itself is free text. `kexec` is the way of the Vu+ models with 4K; `native` means
that the start program of the receiver reads the `STARTUP` files. Any other fact is free too:
just add it. A name that `devices.yaml` uses for one device, such as `address`, is refused.

A model that does not run enigma2 has no `machinebuild`. Use the name that its own software
has for it, as `models/kronos_v2.yaml` does. The tests in `tests/models` read every file in
`models`: whether it can be read, has its sources, answers the questions in the table, and has
nothing private.

Then run the set on that model. `test_description` compares the file with what the image says.

## Connect your own device

The model says what every device of its kind has. What is only true for yours goes in
`devices.yaml`, in [your own private repository](setup.md):

```yaml
devices:
  own-receiver:
    kind: receiver
    model: vuduo4k          # the name of a file in the folder models
    address: 192.0.2.10
    role: free
    properties:
      tuners: 2             # the cards in this one
      signal.satellite: [19.2E, 28.2E]
      signal.switch: diseqc-1.0
```

| Belongs in the model | Belongs in `devices.yaml` |
|---|---|
| `tuner.kinds`: the tuners it can have | `tuners`: how many yours has, and `signal.*`: [what is connected](recording.md#which-signal-is-connected) |
| `diseqc`: what it can send | `signal.switch`: the switch or motor that you have |
| `multiboot`, `multiboot.slots`: room for images | `test_slots` in `settings`: [the slots that a test may break](multiboot.md) |
| `power.deep-standby`: it can switch itself off | `power_switch` and the like in `settings`: [the plug](multiboot.md) that you have |
| | Address, role, hours, and everything secret |

Is something in yours different, such as only a tuner for an antenna? Say so with the whole
name; it wins from the model:

```yaml
    properties:
      model.tuner.kinds: [antenna]
```

There is no file for your model? Leave `model` as enigma2 calls it. Everything works, only the
facts with `model.` are not there, until you [describe it](#describe-a-model).

## Imitate a model

The place `pc-imitation` is [enigma2 on the pc](pc.md) that takes itself for another model:

```yaml
devices:
  as-solo-4k:
    kind: pc-imitation
    settings: {imitates: vusolo4k}
```

It knows the settings of `pc` as well. A test asks for it with `imitates=vusolo4k`. It never
fits a need for `model` or `model.family`, and the report says `imitates vusolo4k`.

**Is it any use? For one thing: Python that looks at the name of the model or at the boot
slots.** We tried it with the Vu+ Solo 4K and openATV:

| Tried | Result |
|---|---|
| Name, brand, chip, remote control and display type in enigma2 | As in the file of the model |
| Choices by the name of the model | The right one, such as no picture in picture during transcoding |
| The screen with the boot slots | Shows the slots; the ordinary pc shows none |
| Commit `825b2f3a12`, a crash while looking at the slots | Crashes before it, works after it |
| The same slots as on the receiver | **No.** With more than one image that starts its kernel with `kexec=1`, and a container cannot change `/proc/cmdline`. enigma2 then gives the recovery slot another name and takes other decisions |
| A model without `start_files` | **No** slots |
| The picture of the remote control | **No**, it is not in the build for the pc |
| The chip as the drivers tell it, tuners, video, CEC, front display | **Nothing** |
| C++ that is built for one model | **No**, this is the build for the pc |

Mounting is imitated too: the files are copied. What enigma2 writes on a slot is lost, and an
error while mounting is not the same: that crash said "not empty" here, not "busy".
So use it to find a crash early. That a screen works on a model, only that model can tell.
