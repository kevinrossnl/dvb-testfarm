# Runners

A runner is the program that carries out the rounds of [your own repository](setup.md).
This page tells which runners a test farm needs, and how to add one. With tests on the pc
or in an image only, one runner is enough. For real receivers you want a second one.

## Which runner for which round

| Round | Workflow | Variable with the label | The computer |
|---|---|---|---|
| In containers: enigma2 on the pc, images, and servers such as VDR and TVHeadend | `tests.yml` | `TESTFARM_RUNNER` | Is fast and has Docker. It may be off at night |
| On receivers | `receiver.yml`, `nightly.yml` | `TESTFARM_RECEIVER_RUNNER` | Is always on, such as a NAS, and can reach the receivers. It does not have to be fast |

Two runners, because the rounds ask for different things:

- A build of enigma2 keeps a computer busy for minutes. A receiver is only free at certain
  hours, and should not wait for that.
- A round in containers needs the Docker of its computer, and with that it can do anything
  there. A round on a receiver does not need it, so do not give it.
- A round on a receiver keeps backups. They must be there in the next round.

One computer can do both. Set both variables, and give its runner what both need.

The label is never in a workflow. Another computer is another value of the variable, and
nothing else changes. Without `TESTFARM_RUNNER` the round uses `docker` on Forgejo and
GitHub's own runner on GitHub. Without `TESTFARM_RECEIVER_RUNNER` a round on a receiver
waits for the label `set-TESTFARM_RECEIVER_RUNNER`, which no runner has.

## Variables and secrets

In the settings of your repository, at Actions:

| Variable | For |
|---|---|
| `TESTFARM_RUNNER` | The label of the runner for containers |
| `TESTFARM_NIGHT_OPTIONS` | Options of pytest for the nightly round in containers |
| `TESTFARM_RECEIVER_RUNNER` | The label of the runner for receivers |
| `TESTFARM_RECEIVER_OPTIONS` | Options of pytest for a round on a receiver. They must name it: `--dut test-receiver --dut-impact=reversible` |

| Secret | For |
|---|---|
| `TESTFARM_SSH_KEY` | The login key of your receivers, the whole file |

## Add a runner on Forgejo

The names below are examples. Choose your own, and keep the real ones in your private
repository.

### 1. The configuration

Install [Forgejo Runner](https://forgejo.org/docs/latest/admin/actions/) on the computer, and
give every runner a folder of its own. For the rounds in containers, its configuration is:

```yaml
runner:
  capacity: 1
  timeout: 3h
  labels:
    - "containers:docker://node:24-trixie"
container:
  valid_volumes:
    - /var/run/docker.sock
```

For the rounds on receivers:

```yaml
runner:
  capacity: 1 # one round at a time
  timeout: 3h
  labels:
    - "receivers:docker://node:24-trixie"
container:
  valid_volumes:
    - testfarm-state
```

`timeout` must be longer than `timeout-minutes` in the workflow. Otherwise the runner stops the
round, and what it changed on a receiver is only put back by the next round.

### 2. The registration

In your private repository: Settings, Actions, Runners, Create new runner. You get a UUID and
a token. Write the token to a file that only the runner can read, and add this to the
configuration:

```yaml
server:
  connections:
    forgejo:
      url: https://forgejo.example.com/
      uuid: 00000000-0000-0000-0000-000000000000
      token_url: file:/data/token
```

The token is a secret, so it never goes into git. The command `forgejo-runner register` is the
old way.

### 3. The first round

1. Start the runner. In the list of runners it must be idle.
2. Set the variable to its label.
3. Start a round by hand: Actions, choose the workflow, Run workflow.

Whoever can push to a repository can run anything on its runners. So never share a runner
with a repository of somebody else, or with a public one.

## Add a runner on GitHub

Settings, Actions, Runners, New self-hosted runner tells what to do. Give it a label of its
own. The rounds run on that computer itself, not in a container. It needs git, Python with
`python3-venv` and, for containers, Docker or, for a receiver, `ssh`. The backups stay on
that computer by themselves.

GitHub's own runners cannot reach your receivers.

## The backups

`~/.local/state/dvb-testfarm` has the backups of your receivers, and what is needed to
finish a round that was cut off. On Forgejo a round runs in a container, so the workflow
puts that folder in the volume `testfarm-state`. A runner that does not allow the volume
leaves it out and starts the round anyway. The step `Kept folder` notices that, and stops
the round before it touches a receiver.

For a folder that your own backup takes along, write its full path instead of
`testfarm-state`, in the workflow and in `valid_volumes`.

Always use the same runner for one receiver. Another runner does not have its backups, and
cannot finish what the first one left.

## Every night

For more than one receiver, or for hours that follow summer time, use the workflow `nightly.yml`
and [a plan](nightly.md#by-itself). It starts by hand only, until you switch on its timer and the
round in `rounds.yaml`. `runner` there is the value of `TESTFARM_RECEIVER_RUNNER`.

For one receiver there is also `receiver.yml`. It starts by hand only. Do that first, and look at
the receiver afterwards. To start it by itself, add the hours below `on:`

```yaml
  schedule:
    - cron: "15 5 * * *" # in UTC
```

- Choose an hour at which the computer of the runner is on and nobody uses the receiver.
- The schedule of the main branch counts, not that of another branch.
- Rounds of this workflow wait for each other. Somebody else's round is kept out by
  [the lock](receiver.md#the-lock) on the receiver.
- [Time windows](configuration.md#time-windows) in `devices.yaml` also hold for a round that
  starts by itself.

## When it does not work

| You see | Do this |
|---|---|
| The round waits for `set-TESTFARM_RECEIVER_RUNNER` | Set the variable `TESTFARM_RECEIVER_RUNNER` |
| The round waits for your own label | The runner is off, busy, or registered for another repository |
| `No receiver is named` | Set `TESTFARM_RECEIVER_OPTIONS`, or give options when you start the round |
| `The backups of the receiver would be gone` | Add `testfarm-state` to `valid_volumes`, and start the runner again |
| `Docker does not answer` | Add the socket to `valid_volumes` of the runner for containers |
| The round stops after an hour or so | Make `timeout` in the configuration of the runner longer |
| Anything else | [When it does not work](setup.md#when-it-does-not-work) for your own repository |
