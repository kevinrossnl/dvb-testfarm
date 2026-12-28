# Your own repository

Your devices, your tests and your reports belong in a private repository of your
own. The template gives you one that runs a round by hand, after every push and
every night, on GitHub or on Forgejo.

You need what [the first run](first-run.md#what-you-need) needs. Do that one first
if dvb-testfarm is new to you.

## Make it

```sh
git clone --depth 1 https://github.com/kevinrossnl/dvb-testfarm.git
cp -r dvb-testfarm/template my-testfarm
cd my-testfarm
git init -b main
git add .
git commit -m "Start from the template"
./round.sh
```

`round.sh` makes the environment, looks whether everything is ready and runs the
tests. The first round builds enigma2, which takes minutes. The end:

```
tests/test_first_run.py ..                                               [100%]
============================== 2 passed in 2.31s ===============================
```

Open `out/report.html` in a browser. In the same folder this shows a test that fails
before a commit of enigma2 and passes after it:

```sh
.venv/bin/python -m dvb_testfarm.replay 102bb5737b replays/t01_saved_empty_setting.py
```

The other files in `replays/` work the same; the command is at the top of each. Leave out
its `--dut-config`, because `devices.yaml` is in this folder.

The template asks for one version of dvb-testfarm, in `requirements.txt`. These pages can
describe something newer; [the list of changes](../CHANGELOG.md) says what came when.

## Is everything ready?

```sh
.venv/bin/python -m dvb_testfarm.check
```

```
ok     python: 3.13.5
ok     dvb-testfarm: v0.2.0
note   git: this repository has no remote, so it is on this computer only
ok     devices.yaml: 1 devices: desk
WRONG  desk (pc): Docker does not answer: Cannot connect to the Docker daemon
       -> start Docker
```

It never shows a secret or an address. It leaves a receiver alone, unless you name it:
`--dut test-receiver` also logs in and looks whether it is healthy.

## Your devices and tests

- Describe your devices in `devices.yaml`; an example of a receiver is in it. For the
  login key and the host key, follow
  [the first run](first-run.md#let-your-computer-log-in-to-the-receiver).
- Put your tests in `tests/`. [Writing tests](writing-tests.md) tells how. The two that
  are there are examples.
- Everything is made again from git, so commit what you want to keep. Only `.venv` and
  `out` are left out.

A secret has a name in `devices.yaml` and its value outside git, in the environment. For
example in `~/.config/testfarm.env`, with lines like `NAME=value`:

```sh
set -a; . ~/.config/testfarm.env; set +a
./round.sh
```

## On GitHub

1. Make an empty repository. Choose **Private**.
2. Push:

   ```sh
   git remote add origin https://github.com/YOUR-LOGIN/my-testfarm.git
   git push -u origin main
   ```

3. Open the tab Actions. The round runs, and has the report as an artifact. To start
   one by hand: Tests, Run workflow.

GitHub's own runners build enigma2 again in every round. That takes time from the
minutes that you have for private repositories. A runner of your own keeps the build: set
the variable `TESTFARM_RUNNER` to its label, see below. That computer needs git, Docker,
Python with `python3-venv` and, for a receiver, `ssh`.

## On Forgejo

1. You need a runner that may use Docker. In its configuration:

   ```yaml
   container:
     valid_volumes:
       - /var/run/docker.sock
   ```

   Whoever can push to a repository with this runner can do anything on its computer.
   Use it for your own repositories only.
2. Make an empty private repository, with Actions switched on in its settings.
3. If the label of the runner is not `docker`, first set the variable
   `TESTFARM_RUNNER`, see below.
4. Push, as above. A round by hand: Actions, Tests, Run workflow.

## Secrets and variables

In the settings of the repository, at Actions. All of them may be missing.

| Secret | For |
|---|---|
| `TESTFARM_SSH_KEY` | The login key of your receivers, the whole file |

| Variable | For |
|---|---|
| `TESTFARM_RUNNER` | The label of another runner |
| `TESTFARM_RECEIVER_RUNNER`, `TESTFARM_RECEIVER_OPTIONS` | Rounds on receivers, on a runner of their own: [runners](runners.md) |
| `TESTFARM_NIGHT_OPTIONS` | Options of pytest for the nightly round, such as `--dut test-receiver`, or [`--dut-if-changed`](configuration.md#only-when-something-changed) |

A secret of `devices.yaml` also needs a line in the workflow, at `env`.

A round in CI uses a receiver only when its options name it, and only on a runner that
can reach it. Put the host key in `known_hosts`. **Keep the folder
`~/.local/state/dvb-testfarm` of the runner:** it has the backups, and what is needed to
finish a round that was cut off. In a container that folder is gone after the round,
unless you add it to `volumes` in the workflow and to `valid_volumes` of the runner.

## Update

Change the version at the end of this line in `requirements.txt`:

```
dvb-testfarm @ git+https://github.com/kevinrossnl/dvb-testfarm.git@v0.2.0
```

The next `./round.sh` makes a new environment. To go back, put the old version back.

## When it does not work

| You see | Do this |
|---|---|
| `could not read Username for 'https://github.com'`, or `Repository not found` | The address or the version in `requirements.txt` is not right |
| `Author identity unknown` from git | Tell git who you are: `git config --global user.name "..."` and `git config --global user.email "..."` |
| `ensurepip is not available` | Install the package `python3-venv` |
| The round on Forgejo waits, or no runner takes it | Set `TESTFARM_RUNNER` to the label of your runner |
| `Docker does not answer` on Forgejo | Add the socket to `valid_volumes`, and start the runner again |
| Anything else about a device | [When it does not work](first-run.md#when-it-does-not-work) in the first run |
