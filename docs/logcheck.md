# New errors in the logs

A test can pass while something else goes wrong: a program crashes in the background, or a
service prints an exception. With `--dut-logcheck` that makes the round fail:

```sh
pytest --dut-logcheck=devices --dut-logcheck=docker:NAME --dut-known=known.yaml --dut-report=out
```

| Value | Which logs |
|---|---|
| `devices` | Those of every device that a test used, as far as its place returns them. For [a receiver](receiver.md#logs) that is the kernel, the system log, enigma2 and its crash reports |
| `docker:NAME` | What the container with this name prints. It must run already when the round starts, such as a server that your tests need |

Only what is new since the start counts. The test itself keeps its outcome, because the error
need not come from it. The round ends with exit status 1, and the terminal and
[the report](report.md) say what was found:

```
new in the logs: desk: Enigma2-debug.log: KeyError: 'x' (2 times)
known in the logs: container web: docker: OSError: no route: https://github.com/example/project/issues/12
```

Without the option nothing changes: new errors on a receiver are then remarks only.

## What is an error

- an exception in Python: its last line;
- a crash report of enigma2;
- the end of a program: a segmentation fault, `Aborted` in Python, broken memory;
- trouble in the kernel or with a disk.

A message with other numbers, such as an address or the number of a process, is the same one.
A line that only says `error` or `warning` does not count: servers print those all day.

## Known errors

An error that is described somewhere does not have to make every round red. Put it in the
same list as [the known deviations](report.md#known-deviations), with `log` instead of `test`:

```yaml
- log: "Enigma2-debug*"
  message: "KeyError: 'x'"
  reference: https://github.com/example/project/issues/12

- log: docker
  container: web
  message: "OSError: *no route*"
  reference: https://github.com/example/project/issues/13
```

| Field | Meaning |
|---|---|
| `log` | The name of the file, without its folder; `docker` for a container |
| `message` | The error, as the terminal and the report show it |
| `reference` | Where it is described |
| `kind`, `model`, `image` | Only on such a device; may be left out |
| `container` | Only in the container with this name; may be left out |

A `*` fits anything. The report proposes an entry for every new error; you decide whether to
use it. These are known as well:

- what `known_messages` names in the [settings of a receiver](receiver.md#logs);
- a crash report in which every error is known;
- the error of a failure that is known itself. In [a replay](pc.md#before-and-after-a-commit)
  the version before the commit has to fail, so its logs do not count at all.

## Containers

- A container that is not there at the start stops the round before the first test.
- If a log cannot be read at the end, the round fails: it is not known whether it was fine.
  Docker cannot read the log of every logging driver.
- A container that was made again during the round is read from its start.
- When a container stopped or was started again, the terminal and the report say so. That
  alone does not make the round fail, because a test may do it on purpose.
- dvb-testfarm only reads: it does not start, stop or change these containers. A container
  that dvb-testfarm starts by itself, such as [a service](services.md), has a new name every
  time and cannot be named here.

## What is private

Addresses, logins, keys, your `private_words`, the names of your devices and the host name of
the container become `***` in the lines of a container, as they do in the logs of a receiver.
The names of devices and containers themselves are in the private report only. Other names
cannot be recognised, so read a report before you share it.
