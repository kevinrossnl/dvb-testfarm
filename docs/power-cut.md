# Power cuts

With a UPS (a battery for a power cut) the test farm can stop in time. This is off until you
describe the UPS. It only decides about tests: **nothing here switches a receiver off.**

Make `supply.yaml` next to `devices.yaml`, in your private repository:

```yaml
nut: {address: ups.example.com, name: ups}
lasts_minutes: 12
stop_after_seconds: 60
keep_minutes: 5
charge: 50
```

and name it in `rounds.yaml`, for [every round](nightly.md):

```yaml
supply: supply.yaml
```

For one run of pytest: `--dut-supply=supply.yaml`. To see what the UPS says now:

```sh
python -m dvb_testfarm.supply supply.yaml
```

## The fields

| Field | Meaning | Default |
|---|---|---|
| `nut` | A UPS that [NUT](https://networkupstools.org) reads: `address`, `name` and `port` | `ups`, 3493 |
| `file` | Instead of `nut`: a file that a program of your own keeps up to date | |
| `lasts_minutes` | How long a full battery lasts with everything on | required |
| `stop_after_seconds` | How long a power cut may take before the tests stop | 60 |
| `keep_minutes` | What has to be left for what comes after the tests, such as shutting down | 0 |
| `charge` | The percentage that a disruptive test needs before it begins | 50 |

**Measure `lasts_minutes` yourself,** with all your devices on. The number that a UPS gives is for
the load of that moment, and it can be far off. Take less than you measured: a battery gets worse.

What is left is the least of three numbers: `lasts_minutes` without the time that passed,
`lasts_minutes` for the charge of that moment, and what the UPS says itself.

## What happens

| Moment | What a round does |
|---|---|
| The UPS runs on its battery | It begins no test. The one that is busy goes on |
| The mains is back before `stop_after_seconds` | It goes on, and nothing was lost |
| After `stop_after_seconds`, or when only `keep_minutes` is left | It stops, and puts every device back first. The outcome is `no result: power` |
| A disruptive test is busy, such as writing an image | It is never cut off. It finishes, and no other begins |

Putting a receiver back can take a minute or two. Count that in `keep_minutes`.

A disruptive test begins only when there is mains and enough charge.

**Unknown is not a power cut.** When the UPS does not answer, a disruptive test has `no result:
power`. All other tests go on.

The exit code of a round is 75, as for `busy`: try it again later. A round does not start again by
itself.

## A file instead of NUT

Use this when only one program may talk to the UPS, or for a UPS without NUT. That program writes
the state at least every minute:

```python
from dvb_testfarm.supply import BATTERY, State, write

write("/path/to/supply.json", State(BATTERY, charge=80, left=600, since=1798570000))
```

`since` is when the battery began, in seconds since 1970. A file older than a minute is `unknown`.
