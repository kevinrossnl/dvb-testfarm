# Rounds over several devices

One command tests a list of devices, by hand or at a fixed time, and gives one outcome:

```sh
python -m dvb_testfarm.nightly run --device test-receiver --device second-receiver
```

Every device gets a round of pytest of its own. It starts as soon as [the queue](queue.md) gives
it everything it needs:

- A device needs itself, so nobody else who uses the queue is on it at the same time.
- Devices that share a source, such as a dish, go one after another, in the order of the list.
- Devices that share nothing run at the same time.
- A device that somebody else keeps using has `no result: busy`. The others do not wait for it.

The [lock on a receiver](receiver.md#the-lock) stays the one that decides there. Whoever does
not use the queue is still kept out by that lock.

## The plan

`rounds.yaml` describes the rounds that you do more often. Keep it next to `devices.yaml`, in your
private repository. The names of the devices are those of `devices.yaml`.

```yaml
queue: ~/.local/state/dvb-testfarm/queue

sources:
  test-receiver: [dish]
  second-receiver: [dish, "network:shared"]

rounds:
  every-night:
    devices: [test-receiver, second-receiver]
    options: [tests, --dut-impact=reversible]
    schedule:
      at: "06:15"
      timezone: Europe/Amsterdam
      runner: receivers
      enabled: false
  other-image:
    devices: [test-receiver]
    options: [tests/image, --dut-impact=disruptive]
    wait: 3600
    schedule: {at: "07:30", days: [sun], timezone: Europe/Amsterdam, runner: receivers}
```

| Field | Meaning | Default |
|---|---|---|
| `queue` | The folder of the queue. It [must survive a restart](queue.md#the-folder), and everybody who shares the devices uses the same one | as in the example |
| `sources` | What a device needs besides itself. With `:shared` others who say so may use it too | nothing |
| `supply` | The file that describes your UPS, next to this one: [power cuts](power-cut.md) | do not look |
| `rounds` | The rounds, by name | required |

A round has:

| Field | Meaning | Default |
|---|---|---|
| `devices` | Which devices, in this order | required |
| `options` | Options of pytest, for every device. The round itself gives `--dut`, `--dut-config`, `--dut-supply`, `--dut-report` and `--junitxml` | none |
| `priority` | The place in the queue: `high`, `normal` or `low` | `low` |
| `wait` | How many seconds a device waits for somebody outside this round | 1800 |
| `schedule` | When it may start by itself | by hand only |

`--dut-allow-in-use` is refused here: that consent is for one round, by whoever starts it. It is
allowed on the command line, after `--`.

## By hand

```sh
python -m dvb_testfarm.nightly list
python -m dvb_testfarm.nightly run every-night
python -m dvb_testfarm.nightly run every-night -- -k menus
```

What comes after `--` goes to pytest.

| Option | Meaning | Default |
|---|---|---|
| `--device NAME` | Instead of a round of the plan. May be repeated; needs no `rounds.yaml` | |
| `--priority`, `--wait SECONDS` | As above, with `--device` | `low`, 1800 |
| `--plan FILE` | Another file than `rounds.yaml` | |
| `--dut-config FILE` | Another file than `devices.yaml` | |
| `--out FOLDER` | Where the outcome goes | `out` |

Ctrl-C stops the round. Every device that is busy is put back first, so give it a moment.

## The outcome

`out/NAME/round.md`, or `out/by-hand/round.md`, is the outcome of the whole round:

```text
# Round of 2027-01-06 05:15 UTC

|  | Device | Outcome | Passed | Failed | No result | Skipped | Minutes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Vu+ Solo 4K | passed | 14 | 0 | 0 | 2 | 9 |
| 2 | receiver | no result: busy | 0 | 0 | 0 | 0 | 0 |
```

It has no names of devices, rounds, tests or people, and no addresses. A device is its number in
the list and its model; a model that dvb-testfarm does not know is only its kind. It is there
from the begin: `not finished` means that the round was cut off.

**Only this file is made to share.** The folder of each device, `out/NAME/1` and so on, is
private. It has [the report](report.md), `junit.xml` and `log.txt`, with everything pytest said.

| Outcome | What it means | Exit code |
|---|---|---|
| `passed` | Something was tested, and nothing failed | 0 |
| `failed` | At least one test failed | 1 |
| `no result: busy` | Somebody else kept using the device, or the slot was lost | 75 |
| `no result: power` | There was a [power cut](power-cut.md) | 75 |
| `no result: nothing ran` | Every test was skipped, such as outside the [time window](configuration.md#time-windows) | 1 |
| `no result:` with another reason | The test farm went wrong; see `log.txt` | 1 |

The exit code is 1 if any device gives 1, and otherwise 75 if any was busy or had no power. It is 2, and nothing
starts, when there is a mistake in a file or an option.

## By itself

Nothing starts by itself until you did two things: `enabled: true` in the schedule, and a timer
that asks what is due:

```sh
python -m dvb_testfarm.nightly due --runner receivers
```

| Field | Meaning | Default |
|---|---|---|
| `at` | The time on the clock, in quotes | required |
| `days` | On which days, such as `[sat, sun]` | every day |
| `timezone` | Of that clock | required |
| `runner` | The label of the runner that does it. One device always has the same runner, because that has its backups | required |
| `enabled` | `true`: it may start by itself | `false` |

`due` does the rounds of the runner after `--runner` that had to start less than an hour ago
(`--late MINUTES`), each of them once. So the timer may look more often than needed, and must: that
of GitHub and Forgejo is in UTC and does not know summer time. `list` gives the line that covers
both:

```text
every-night  test-receiver,second-receiver  06:15 Europe/Amsterdam  receivers  off  cron: "15 4,5 * * *"
```

A round that did not start within that hour, because the runner was off or busy, is left out until
the next time. A round that was cut off does not start again by itself. What has started is
remembered in the folder of the queue.

In the workflow, `timeout-minutes` is for all devices together, with the waiting.

The time decides when a round starts. How late a receiver may still be used is up to its
[time windows](configuration.md#time-windows): after the end no new test starts.
