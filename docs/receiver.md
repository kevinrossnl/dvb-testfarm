# A real receiver

With `kind: receiver` a test runs on your own receiver, through ssh. dvb-testfarm itself
writes one thing on the receiver, the [lock](#the-lock); it does not change anything else
by itself.

`safe` is a promise by whoever writes the test. `dut.write` and the like are refused in such a
test, and so is every call to OpenWebif that does more than read. **`dut.run` runs whatever the
test asks and is not stopped.** So the receiver is compared before and after, and [what changed
on the storage of the image is told](#what-a-safe-test-changed). It is not put back. A
reversible test may change something, and [everything is
put back](#a-test-that-changes-something). Disruptive tests do not run on a receiver yet.

## Set up

1. Make a login key without a passphrase for the tests, and put the public part
   on the receiver, in `/etc/dropbear/authorized_keys` or
   `/home/root/.ssh/authorized_keys`:

   ```sh
   ssh-keygen -t ed25519 -f ~/.ssh/testfarm -N ""
   ```

2. Put the host key of the receiver in a `known_hosts` file. Compare the
   fingerprint with what the receiver itself shows before you trust it:

   ```sh
   ssh-keyscan 192.0.2.10 > ~/.ssh/testfarm-known-hosts
   ssh-keygen -lf ~/.ssh/testfarm-known-hosts
   ```

3. Describe the receiver in `devices.yaml`:

   ```yaml
   devices:
     test-receiver:
       kind: receiver
       address: 192.0.2.10
       role: free
       settings:
         key_file: ~/.ssh/testfarm
         known_hosts: ~/.ssh/testfarm-known-hosts
         lock_dir: /media/hdd
   ```

You need the program `ssh` on your computer. The receiver needs an ssh server and
the usual tools of busybox, nothing else.

A host key that is unknown or has changed is always refused; dvb-testfarm never
adds a key. Every image has its own host key. If you start more than one image,
put the keys of all of them in the file.

## Settings

| Setting | Meaning | Default |
|---|---|---|
| `key_file` | The private login key | required |
| `known_hosts` | The file with the host key of the receiver | required |
| `user` | The login name | `root` |
| `port` | The port of ssh | 22 |
| `owner` | Your name in the lock; others see it when they have to wait | your login and computer |
| `lock_dir` | The directory of the lock on the receiver | `/etc` |
| `lock_minutes` | After how many minutes the lock expires if nobody extends it | 15 |
| `single_image` | `true`: you use one image, although the receiver can start more | `false` |
| `min_free_mb` | The free room the image needs | 10 |
| `quiet_minutes` | No timer may start within this time | 30 |
| `work_dir` | Where backups and unfinished rounds are kept on your computer | `~/.local/state/dvb-testfarm` |
| `expected_changes` | What your receiver changes by itself, see [below](#before-and-after) | none |
| `known_messages` | Errors in the logs that you know about, see [below](#logs) | none |
| `enigma2_source` | A clone of enigma2 on your computer, for [a commit](#a-commit-of-enigma2) | none |
| `private_words` | Words to remove from the logs, such as names | none |

Paths on your computer are full paths or start with `~`. `work_dir` must be
outside any git repository.

## What happens in a round

1. The lock is placed. If somebody else has it, the test waits, at most
   `max_wait` seconds. Then it has no result: `busy`, with the name and the end time.
2. A round that was cut off earlier is finished.
3. The first test of a run makes a backup.
4. The health check.
5. The state is recorded. For a reversible test, everything it may change is copied.
6. The test runs.
7. The new lines of the logs are fetched, what changed is put back, the state is compared,
   and the lock is removed.

### The lock

The lock is the file `dvb-testfarm.lock`, with your name, a begin and an end. It
is on the receiver, so everybody who uses dvb-testfarm sees it, from any
computer. Other programs, and people with a remote control, do not.

- It is extended during a long test, and expires by itself when your computer
  disappears.
- Only its owner removes it. After it has expired somebody else may take it over.
- It survives a restart. The clock of the receiver does not matter: until a
  restart the time since the start of the receiver counts, after a restart the
  clocks of the computers, with a margin of a minute.
- While the lock changes there is, for a moment, also a directory
  `/tmp/dvb-testfarm.mutex` and a file `dvb-testfarm.lock.new`.

**A receiver with more than one image.** Every image has its own files, so a lock
in `/etc` cannot be seen from the other images. dvb-testfarm refuses that. Choose a
directory on a disk that every image mounts at the same path, for example
`/media/hdd`. An image that does not mount that disk does not see the lock. If you
use one image only, `single_image: true` is enough.

Network storage and `/tmp` are refused: several receivers may share the first, and
the second does not survive a restart.

### Health

The receiver is *busy*, and the test does not run, whatever `on_unhealthy` says,
when

- a recording is running, also one that was started with the remote control;
- a timer is active or starts within `quiet_minutes`;
- it streams to another device.

It is *unhealthy* when

- enigma2 is not running, or started less than a minute ago;
- there is too little room, or the storage is read-only;
- software is being installed;
- the clock is more than two minutes off, because timers then say nothing.

Not checked: timers for switching off or restarting (power timers of some images),
and somebody who is just watching television. That is what `role: in-use` and
`windows` are for.

### Before and after

These are recorded before the test and compared after it: settings, channel lists,
timers and all other files in `/etc/enigma2`, the `.xml` files in `/etc/tuxbox`,
standby, the running image and its version, the files that choose an image
(`/boot/STARTUP*`), the files of the network and of cron, whether cron runs, and the
installed packages, and the size, time, rights and owner of every installed program and
of every file of enigma2, and where links go to.

Only names and fingerprints leave the receiver, never values. Of a setting or file
that looks like a secret only its presence is recorded; you will not see that a
password changed. enigma2 writes its settings when it stops, so a setting that
changed in its memory is not visible either.

A difference means: no result, `not restored`, with the names. The receiver is not
used again in that run. Some things change by themselves:

| Name | Why |
|---|---|
| `setting:config.misc.startCounter` | enigma2 counts its starts |
| `setting:config.misc.nextWakeup` | enigma2 plans the next time to wake up |
| `setting:config.*.shutdownOK` | enigma2 notes that it was shut down properly |
| `setting:config.*.lastfulljobtrashtime` | enigma2 notes when it emptied the trash |
| `file:/etc/enigma2/epg.dat*` | enigma2 stores the programme guide |
| `file:/etc/enigma2/profile` | enigma2 stores how long each step of its start took |
| `file:/etc/enigma2/MetrixWeather.dat` | the skin of openATV stores the last weather |

Add your own, always with the reason. `*` fits anything:

```yaml
expected_changes:
  - "file:/usr/share/example/cache.db because the plugin stores what it downloaded"
  - "setting:config.plugins.epgimport.* because the plugin notes its last import"
```

### What a safe test changed

Nothing is put back after a safe test, so it has to be seen. A setting, a channel list, a
program or a file of enigma2 that differs means `not restored`, as above. For a safe test
**every other file on the storage of the image** is compared too: size, times, rights and
owner, also in `/home/root` and the rest of `/etc`. The time of the last change is the one that
the system notes itself, so a program cannot hide it. You find the names in the
remarks, in the summary of pytest and in the reports:

```text
changed during a safe test, and not put back: /home/root/new (new)
```

This works with the tools of 31 images, old and new and of several makers, tried in a
container. It reads the names of ten to twenty thousand files, so it takes some seconds before and
after each safe test, and longer on a slow receiver.

The test itself keeps its outcome, because the receiver may have done it by itself: then add
it to [`expected_changes`](#before-and-after), as `file:/full/path`. Logs and the like are left out;
they are [in this table](#what-you-can-do).

**Not seen**, so keep to your promise:

- files on other disks, such as `/media/hdd`, on network storage, and in `/tmp` and `/run`;
- what only changes in memory, such as another channel, the volume, or a setting that enigma2
  has not saved yet;
- a change in a setting that looks like a secret.

### Backup

The backup has the settings, channel lists and other files of `/etc/enigma2`, and the
`.xml` files of `/etc/tuxbox`. The last 20 per receiver are kept, in
`WORK_DIR/NAME/backups`.

**It is not complete.** Whatever looks like a secret stays on the receiver:
passwords and pin codes in the settings, tokens, keys, and channel lists with
internet streams, because their addresses often hold a login. `LEFT-OUT.txt` in the
backup lists the names. Files over 4 MB are left out too. Your computer checks the
backup again before it is stored. The check looks at names and patterns, so it
cannot recognise every secret; keep the backups to yourself.

### Logs

You get the lines that were added during the test, from the kernel, the system log,
enigma2 and its crash reports. Addresses, the name of the receiver, logins, long
codes, names of recordings and your `private_words` are replaced by `***`. Other names
cannot be recognised, so read a log before you share it.

New errors are reported even if the test passed, in the summary of pytest and as
`dut.remarks` in the JUnit XML: exceptions in Python, crash reports, crashes of a
program, errors of the kernel and of a disk, and a restart. If you know about one, add
the message, as it is in the report, and where it is explained:

```yaml
known_messages:
  - "kernel: *I/O error, dev sr0* because example/drivers#12"
```

### A round that was cut off

If your computer stops halfway, the lock stays until it expires, and the state from
before the test is in `work_dir`. The next round from the same computer takes over its
own lock at once, stops the command that was still running, puts back what a reversible
test changed, compares, and reports what is different. Another computer waits until the lock has expired and says that a round
was never finished.

## A test that changes something

```python
@pytest.mark.dut("receiver", impact="reversible")
def test_a_file(dut):
    dut.write("/etc/enigma2/userbouquet.example.tv", b"#NAME A test\n")
```

It needs `--dut-impact=reversible`, and `impact: reversible` for the receiver in
`devices.yaml`. [An example](../examples/test_reversible.py) changes a setting, a timer and
a file.

**enigma2 is started again after every such test**, about half a minute without a picture. A
setting that changed in its memory cannot be seen from outside, so this is the only way to
be sure. If the receiver was in standby it goes back there; that takes OpenWebif.

What happens, on top of the steps above:

1. The receiver copies its settings and channel lists to a folder of its own,
   `/var/lib/dvb-testfarm`, with a script that puts them back. The folder stays on the
   storage of the image, only root can read it, and it is removed after the test. It
   holds your settings with their passwords. Files that are a secret themselves, such as
   a token, are not copied, and a test cannot write them.
2. Tasks that the receiver runs by the clock are stopped: `crond` and the like. **Plugins
   that do something at a set time, inside enigma2, are not stopped.**
3. The test runs. A file that `dut.write` is about to change is copied first.
4. enigma2 stops, everything is put back, and the content is compared with sums that were
   made before the test. enigma2 and the tasks start again.
   A new crash log is removed: it is in the report, and with it on the receiver enigma2 would
   start with a message about it. On network storage it stays: another receiver may have
   written it, and then the crash in the report is not of this one either.
5. The state is compared, as for every test.

If your computer stops halfway, the next round puts everything back first, also from
another computer. It does not do that for a round of more than a day ago, because you may
have changed settings since then: it tells you what to run on the receiver.

### What you can do

| Call | Does |
|---|---|
| `dut.write(path, data)` | Writes a file in a folder that exists |
| `dut.keep(path)` | Says that a command is going to change this file, so that it is put back |
| `dut.cover(path)` | Puts a copy over a file. What is written there goes to the copy; the file itself is never touched. After a restart of the receiver the copy is gone. Use it for what the receiver needs to be reached, such as `/etc/network/interfaces` |
| `dut.restart()` | Stops enigma2 in the usual way, so that it saves, and starts it again. `dut.stop_program()` and `dut.start_program()` do half of it; `dut.stop_enigma2()` and `dut.start_enigma2()` are their older names |
| `dut.python(source)` | Runs Python inside enigma2, as [on the pc](pc.md#in-a-test). Ask for it with the need `enigma2.python` |
| `dut.install(folder)` | [A build of your own](#a-build-of-your-own) |
| `dut.sleep()`, `dut.wake()` | [Standby](#standby) |
| `dut.protect(services)` | [Parental control](#parental-control) |

Files in `/boot`, `/dev`, `/proc` and `/sys` are refused, also when a receiver shows those of
`/boot` in `/` a second time, such as `/STARTUP`. So are files on network
storage and files with a second name (a hard link).

**What you change with `dut.run` alone is only put back in `/etc/enigma2` and `/etc/tuxbox`.**
For another file, call `dut.keep` first. Installing a package is not put back; you get
`not restored`, with its name.

What else changed on the storage of the image during the test is named in the remarks. That
can also be something that the receiver does by itself. A file in `/etc` that was written again
with the same content and rights is not named. Neither is this:

| Name | Why |
|---|---|
| `/var/log/**`, `/home/root/logs/**` | logs; what is new in them is in the report |
| `/var/run/**`, `/var/lock/**`, `/var/volatile/**` | only for this start of the receiver |
| `/var/local/profile` | enigma2 stores how long each step of its start took |
| `/var/lib/samba/brlock.tdb`, `/var/lib/samba/g_lock.tdb`, `/var/lib/samba/gencache.tdb`, `/var/lib/samba/leases.tdb`, `/var/lib/samba/locking.tdb`, `/var/lib/samba/names.tdb`, `/var/lib/samba/smbd_cleanupd.tdb`, `/var/lib/samba/smbXsrv_*.tdb`, `/var/lib/samba/msg.*/**` | Samba notes who is connected |

Something that only your receiver does goes in `expected_changes`, as `file:/full/path`.
Not seen are changes on other disks, and in `/tmp` and `/run`. A recording goes where the settings of the receiver say. When
that is a folder of another device, the new files there are named, but they stay.

Of a file that is put back, the content, rights, owner and time are as before. A file with a
second name (a hard link) comes back as a file of its own.

### One setting, three ways

The test chooses the connection:

```python
from dvb_testfarm.settings import Settings

settings = Settings(dut, via="ssh")
settings.set("config.usage.setup_level", "simple")
dut.restart()
assert settings.get("config.usage.setup_level") == "simple"
```

| `via` | How | Ask for |
|---|---|---|
| `ssh` | In the file with settings, while enigma2 is stopped | nothing |
| `helper` | Inside enigma2, with `dut.python` | `enigma2.python` |
| `openwebif` | The way a browser does it | `openwebif`, a property you add in `devices.yaml` |

A value is the text that stands in the file, and `None` means the default. A setting that may
hold a password is refused.

### Standby

```python
@pytest.mark.dut("receiver", impact="reversible")
def test_in_standby(dut):
    dut.sleep()
    assert dut.asleep()
    dut.wake()
```

`dut.sleep()` and `dut.wake()` wait until it is so, at most half a minute, and do nothing when
it is so already. `dut.asleep()` only looks, so a safe test can call it too; it returns `None`
when the receiver does not say. After the test standby is as it was before. For enigma2 this
takes OpenWebif. This is not deep standby: that switches the receiver off.

### Parental control

The pin is `***` in everything that comes out: the terminal, logs and reports. Only where these
digits are part of a longer number they stay.

```python
CHANNEL = "1:0:19:1:2:3:C00000:0:0:0:"


@pytest.mark.dut("receiver", impact="reversible")
def test_behind_the_pin(dut):
    dut.protect([CHANNEL], menus=["plugin_browser"])
    assert dut.protected()
```

`dut.protect` turns it on with the pin `4711`, or the one in `pin="1234"`. Only what you name is
behind the pin: channels and bouquets by their reference, and menus by the name that the image
has for them in `config.ParentalControl.config_sections`. An image that does not know a menu says
nothing about it. enigma2 is started again for this, so the receiver is on afterwards.

There is no call to turn it off. After the test, or in the next round when it was cut off, the
settings and the list of protected channels are put back as they were, also a pin and a list of
your own. Those never leave the receiver. `dut.protected()` only looks, in the file with
settings: a change in the memory of enigma2 is not seen until it stops.

### The helper

`dut.python` needs a small plugin in enigma2. It is only there for a test that asks for
`enigma2.python`, so such a test starts enigma2 once more. The plugin listens on a socket in
its own folder, which only root can open, and not on the network. After the test it is gone.

### A build of your own

`dut.install(folder)` puts a build in place of what the image has, and starts it. The folder
looks like the receiver; `make install DESTDIR=folder` makes it. Everything in it goes along,
and that matters: the program and the Python that was made with it (`enigma.py`) belong
together, so a build with only one of them is refused. If the build needs a library that the
receiver does not have, it is not started, and you get the name. Compiled Python that belongs
to the old files is taken away. After the test the originals are back, and their content
is checked.

### A commit of enigma2

With `enigma2_source` a test can ask for the Python of one commit, and
[a replay](pc.md#before-and-after-a-commit) works on a receiver:

```sh
python -m dvb_testfarm.replay 5700187e43 replays/t12_lost_name_servers_receiver.py \
    --dut-config devices.yaml --dut test-receiver --dut-impact=reversible
```

Only the files that the commit changes are replaced, as they were before or after it. All
others are those of the image. If they are far apart in time they may not fit; a control in
the test shows that. A commit that changes more than Python is refused.

## In a test

- `dut.run` starts a login for every command, about half a second each. When a command
  takes too long, or after Ctrl-C, it is stopped on the receiver as well.
- `dut.read` refuses a file that may hold a secret, such as the settings. Ask for the
  line you need: `dut.run(["grep", "^config.usage.", "/etc/enigma2/settings"])`.
- `dut.write`, `dut.keep` and `dut.cover` are refused in a safe test, and `OpenWebif(dut)`
  [only reads](openwebif.md#on-a-receiver) there. `dut.run` runs whatever the test asks: call
  only what reads. [What changed](#what-a-safe-test-changed) is told afterwards.
- `forbidden` in `devices.yaml` also stops `dut.run` for a command with that name, such
  as `reboot`. It does not look inside a script.
