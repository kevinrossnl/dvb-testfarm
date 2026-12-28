# The queue

Some things can only be used by one round at a time: a dish, a receiver, a build folder. With
the queue a round gets a slot on what it needs, or waits for its turn. Such a thing is a
`source`. You choose the names; nothing has to be set up first.

A [receiver has its own lock](receiver.md#the-lock), on the receiver itself, and it stays the
one that decides there. The queue adds an order, and works for things that cannot hold a file.

## A whole round

```sh
python -m dvb_testfarm.queue run --folder /srv/dvb-queue --source dish -- pytest tests
```

| Option | Meaning | Default |
|---|---|---|
| `--folder DIR` | Where the queue is; the same for everybody who shares the sources | |
| `--source NAME` | What the round needs; may be given more than once | |
| `--name NAME` | Who others see when they have to wait | your login and computer |
| `--priority` | `high`, `normal` or `low` | `normal` |
| `--wait SECONDS` | How long to wait for a turn; `0` is not at all | 600 |
| `--minutes N` | How long the slot stays when the round stops without a word | 15 |

The exit code is that of the command. When the turn does not come in time, the command does
not run, the exit code is 75, and the message says who is in the way:

```text
no result: busy: dish is used by nightly until 02:15 UTC
```

## In Python

```python
import pytest

from dvb_testfarm.queue import Queue


@pytest.fixture(scope="session")
def dish():
    with Queue("/srv/dvb-queue").slot("dish", name="nightly", wait=600) as slot:
        yield slot
```

A test that uses this fixture has `no result: busy` when the turn does not come. `slot()` takes
the sources, `name`, `priority`, `wait` and `minutes`, as above, but without `wait` it does not
wait. Call `slot.confirm()` before something that would disturb somebody else: it raises
`busy` when the slot [was lost](#when-something-goes-wrong).

## Who goes first

1. The highest priority.
2. Within a priority: who asked first.

A round gets all of its sources together, or none. Somebody later in the queue may only pass a
round that waits for something else. Say the dish is used, one round waits for the dish and the
receiver, and a later round needs only the receiver: that one goes first. A round with many
sources can therefore wait long when there are many small ones. Give it a higher priority.

**Sharing.** `--source docker:shared` lets others in who also say `:shared`. Somebody who asks
for `docker` gets it alone. While that round waits, no later one with the same or a lower
priority joins.

## See the queue

```sh
python -m dvb_testfarm.queue list --folder /srv/dvb-queue
```

```text
1  runs   normal  dish,docker:shared  nightly  until 08:15 UTC
2  waits  high    dish                mine     for nightly
3  next   normal  receiver            other
```

`next` may start, and does so within seconds. `--json` gives the same for a program that shows
the queue, such as a dashboard: `number`, `name`, `state`, `priority`, `sources` (`true` is
shared), `asked`, `begin` and `end` in seconds since 1970, and `waits_for`, a list of numbers.
Looking changes nothing.

The name is shown as you give it. Leave out what is private when you share the output.

## When something goes wrong

| What happens | What the queue does |
|---|---|
| The round fails, or you press Ctrl-C | The slot is given back |
| The round is killed, or the computer restarts | The slot stays, and expires after `--minutes`. The next round says that it was never finished |
| Somebody who waits is killed | The place in the queue is gone after a minute and a half |
| The computer slept, and somebody else took the slot | The round ends with `no result: busy`, also when its command passed. A command that failed keeps its own exit code |
| The file cannot be read | Nobody starts, and nothing is overwritten. The message says which file to remove |

If only the program that holds the slot is killed, and not the command it started, that command
goes on while the slot expires. Stop both.

## The folder

- It must survive a restart. A folder in memory, such as `/tmp` on some systems, is refused.
- The computers must see each other's locks (`flock`) there. A disk of this computer does.
  Network storage often does, but try it first: start two rounds, and see one wait.
- Everybody needs to write there. With more than one login, use a folder of a group, with
  `chmod g+s` and `umask 002`.
- The end times use the clocks of the computers, with a margin of a minute. A clock that is
  further off can let a slot expire too early; the round that had it then has no result.

It works for who uses it. Somebody who starts a test without the queue is not stopped.
