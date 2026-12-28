# First run

In about fifteen minutes you see both halves of dvb-testfarm work:

1. a test that fails before a commit of enigma2 and passes after it, on the pc;
2. one safe test that runs on the pc and on your own receiver, with proof that the
   receiver is as it was.

You can stop after part 1 if you have no receiver to spare.

## What you need

- Linux, or WSL on Windows. Type every command below in that terminal.
- git and Python 3.11 or newer. On Debian and Ubuntu also `python3-venv`.
- Docker, about 20 GB of free disk space, and an internet connection. `docker system df` shows
  what is in use. `docker version`
  must show a client *and* a server, and `docker buildx version` a version. On Debian and
  Ubuntu buildx can be a package of its own, `docker-buildx`.
- For part 2: a receiver that nobody is watching, with an ssh server, and the program
  `ssh` on your computer.

## Install

```sh
git clone https://github.com/kevinrossnl/dvb-testfarm.git
cd dvb-testfarm
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
```

In a new terminal, go to this folder and run `. .venv/bin/activate` again.

## Part 1: before and after a commit

A setting in enigma2 can have an empty text as its value. Up to commit `102bb5737b`
of openATV, putting such a setting back to its default did not count as a change, so
it was not saved. This runs the same test on both versions:

```sh
python -m dvb_testfarm.replay 102bb5737b replays/t01_saved_empty_setting.py \
    --dut-config replays/devices.yaml
```

The first time, Docker downloads more than 600 MB and builds enigma2. That takes
minutes, and pytest tells you so:

```
pc: comparing commit 102bb5737b^ with the builds; the first time this downloads the build environment and the history of enigma2
pc: building enigma2 2801f1a328af; this takes minutes, but only once
pc: enigma2 is built
```

After that the same command takes about ten seconds. The end of the output:

```
                                                                   before                  after
replays/t01_saved_empty_setting.py::test_empty_value               failed at 2801f1a328af  passed at 102bb5737b8a
replays/t01_saved_empty_setting.py::test_ordinary_value (control)  passed at 2801f1a328af  passed at 102bb5737b8a

replays/t01_saved_empty_setting.py::test_empty_value, failed before:
  AssertionError: saved as "" and put back to its default "on", but enigma2 says that nothing changed
  assert False

PROVEN  fails without the commit, passes with it
```

How to read it:

- `test_empty_value` failed on the version before the commit and passed on the one
  after it. Behind each outcome is the commit that was tested.
- The control passed on both. So the older version works, apart from this fault.
- `F`, `FAILED` and a long log of enigma2 higher up are right: the test *must* fail
  before the commit. Look at the last line.

## Part 2: one test on the pc and on a receiver

`examples/test_first_run.py` has two safe tests. They check that enigma2 runs, and that
the files with its menus and keys can be read. They change nothing.

### Describe your devices

Your own `devices.yaml` holds your addresses, so it does not belong in this folder:

```sh
mkdir -p ~/testfarm
nano ~/testfarm/devices.yaml # or another editor
```

Put this in it. Use the address of your receiver in place of `192.0.2.10`, here and in
the commands below:

```yaml
devices:
  desk:
    kind: pc
    settings:
      builds: [2801f1a328af7bc9b431dab30a2058bc0e41bc4b] # the one from part 1

  test-receiver:
    kind: receiver
    address: 192.0.2.10
    role: free
    settings:
      key_file: ~/.ssh/testfarm
      known_hosts: ~/.ssh/testfarm-known-hosts
      lock_dir: /media/hdd
```

`lock_dir` must be on a disk inside the receiver, not on the network. Without such a
disk, and with one image on the receiver, replace that line by `single_image: true`.

### On the pc

```sh
python -m pytest examples/test_first_run.py --dut-config ~/testfarm/devices.yaml
```

```
examples/test_first_run.py ..                                            [100%]

============================== 2 passed in 2.22s ===============================
```

The receiver was not used, although it is in the file: these tests can do without one,
and dvb-testfarm then never takes a receiver by itself.

### Let your computer log in to the receiver

The tests log in with a key. Do you have one already, without a passphrase? Put its
name at `key_file` and skip this command. Otherwise make one, and add the content of
`~/.ssh/testfarm.pub` as a line to `/etc/dropbear/authorized_keys` on the receiver:

```sh
ssh-keygen -t ed25519 -f ~/.ssh/testfarm -N ""
```

Then store the host key of the receiver, so that your computer knows it is the right one:

```sh
ssh-keyscan 192.0.2.10 > ~/.ssh/testfarm-known-hosts
ssh-keygen -lf ~/.ssh/testfarm-known-hosts
```

Compare this fingerprint with the one the receiver gives itself. For the line with
`ED25519`, type this on the receiver:

```
dropbearkey -y -f /etc/dropbear/dropbear_ed25519_host_key
```

Try it. This must print `it works`, without a question:

```sh
ssh -i ~/.ssh/testfarm -o BatchMode=yes -o UserKnownHostsFile=~/.ssh/testfarm-known-hosts \
    root@192.0.2.10 echo it works
```

### On the receiver

The same command, and now you ask for the receiver:

```sh
python -m pytest examples/test_first_run.py --dut-config ~/testfarm/devices.yaml \
    --dut test-receiver
```

```
examples/test_first_run.py ..                                            [100%]

============================== 2 passed in 34.99s ==============================
```

`passed` says more than that the test was right. For each test dvb-testfarm

1. locked the receiver, with your name and an end time;
2. checked that it was healthy, was not recording, and had no timer about to start;
3. recorded its settings, channel lists, packages, start files and standby;
4. ran the test, and fetched the new lines of the logs;
5. recorded everything again and compared. **Any difference gives `no result: not
   restored`, with the names.** So `passed` means: nothing differed, apart from the few
   things a receiver changes by itself, [listed here](receiver.md#before-and-after);
6. removed the lock.

See for yourself that the lock is gone. This must say `No such file or directory`:

```sh
ssh -i ~/.ssh/testfarm -o UserKnownHostsFile=~/.ssh/testfarm-known-hosts \
    root@192.0.2.10 ls /media/hdd/dvb-testfarm.lock
```

The first test of a run also made a backup, in
`~/.local/state/dvb-testfarm/test-receiver/backups`. It is
[not complete](receiver.md#backup): what looks like a secret stays on the receiver.

## When it does not work

| You see | Do this |
|---|---|
| `the command docker was not found`, or `Cannot connect to the Docker daemon` | Start Docker. In WSL with Docker Desktop: Settings, Resources, WSL integration, and switch on your distribution |
| `permission denied while trying to connect to the Docker daemon` | Add yourself to the group: `sudo usermod -aG docker $USER`, and log in again. Whoever is in that group can do anything on this computer |
| `the buildx component is missing` | Install the package `docker-buildx` |
| `ensurepip is not available` | Install the package `python3-venv`, remove the folder `.venv`, and make it again |
| `docker build failed` | Look at the last lines. Often it is the internet connection; run the command again |
| `Permission denied (publickey)`, or `the receiver refused the login key` | The key is not on the receiver, or `key_file` is another key. In WSL, keep the key in your home directory there, not under `/mnt`, and run `chmod 600` on it |
| `Host key verification failed`, or `check the key by hand` | The host key is not in the file, or the receiver started another image. Compare the fingerprint again before you add it |
| `no result: busy` | The receiver is recording, a timer starts soon, or somebody else has the lock. The message says which |
| `no result: unhealthy` | The message says what is wrong. enigma2 must run for at least a minute |
| `skipped` | Add `-rs` to see the reason for every device |

## Next

- [Writing tests](writing-tests.md) and [Configuration](configuration.md)
- [enigma2 on the pc](pc.md), also about removing the images again
- [A real receiver](receiver.md)
