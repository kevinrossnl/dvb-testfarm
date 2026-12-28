# A system of your own

A receiver does not have to run enigma2. What it runs is its *system*: enigma2 is one,
[Neutrino](neutrino.md) is another, and you can add your own. The lock, the backup, the comparison, putting back and the logs then work as
they do for enigma2; [a real receiver](receiver.md) explains them. A system only says what is
different: the name of the program, where its files are, and how to ask it something.

This is for a real receiver, reached with ssh. A program in a container is
[a place of your own](your-place.md); [say there which system it runs](#in-a-container).

## Choose a system

In `devices.yaml`:

```yaml
enable: [lantern]
devices:
  test-receiver:
    kind: receiver
    system: lantern
    address: 192.0.2.10
```

Without `system` it is `enigma2`. A system of another package has to be in `enable`, like a kind of
place. It gets no further than that: it is not loaded before you allow it.

In a test:

```python
@pytest.mark.dut("system=lantern", impact="safe")
def test_channels(dut):
    assert b"one" in dut.read("/etc/lantern/channels")
```

**A test that names no system only runs on enigma2.** Its paths and commands were written for
that, and mean something else on another receiver. Nothing on the command line changes this, and
a property of the system is not enough. A test for two systems says so twice:

```python
@pytest.mark.parametrize(
    "name",
    [
        pytest.param("enigma2", marks=pytest.mark.dut("system=enigma2", impact="safe")),
        pytest.param("lantern", marks=pytest.mark.dut("system=lantern", impact="safe")),
    ],
)
def test_the_name(dut, name):
    assert dut.system.name == name
```

## Write one

```python
"""The system `lantern`."""

from dvb_testfarm.systems import ProgramError, System


class Lantern(System):
    name = "lantern"
    program = "lanternd"
    start = "/etc/init.d/lantern start"
    stop = "/etc/init.d/lantern stop"

    folders = {"/etc/lantern": "*"}
    settings_file = "/etc/lantern/lantern.conf"
    program_folders = ("/usr/lib/lantern",)
    expected = (("setting:starts", "lantern counts its starts"),)
    log_folders = ("/var/lantern",)
    log_names = ("lantern*.log",)

    def versions(self, ask):
        return {"version": ask("cat /etc/lantern-release").strip()}

    def asleep(self, dut):
        return dut.run(["lantern-control", "asleep"]).code == 0

    def sleep(self, dut):
        if dut.run(["lantern-control", "sleep"]).code:
            raise ProgramError("lantern-control refused it")
```

pytest finds it by its name in `pyproject.toml`:

```toml
[project.entry-points."dvb_testfarm.systems"]
lantern = "lantern_system:Lantern"
```

Install the package where dvb-testfarm is, and again after a change of these lines. Whole
examples are [the one of enigma2](../src/dvb_testfarm/systems/enigma2.py) and
[the one of Neutrino](../src/dvb_testfarm/systems/neutrino.py).

## What a system says

These four are required:

| Name | Meaning |
|---|---|
| `name` | The name in `devices.yaml`, in `system=NAME` and in messages |
| `program` | The name the kernel gives its process, as in `/proc/N/comm`; at most 15 characters |
| `start` | Shell: start the program. If it becomes a child of the login, first `unset DVB_TESTFARM_RUN DVB_TESTFARM_ROUND`, or it is stopped with the round. `init` and services need nothing |
| `stop` | Shell: stop it in the usual way, so that it saves its settings. It may return at once: dvb-testfarm waits up to a minute. If that cannot be: print why and `return 1` |

Leave out what your system does not have. **What you leave out is not looked at**: without
`folders` nothing is in the backup, and nothing but `dut.write` and `dut.keep` is put back.

| Name | Meaning |
|---|---|
| `folders` | `{folder: which files}`: all of the folder is put back after a reversible test; the files, `"*"` or a pattern such as `"*.xml"`, are compared and in the backup |
| `settings_file` | A file with `NAME=value` lines, in one of those folders. It is compared by name, so that a message can say which setting changed |
| `skipped` | A regular expression for `grep -E`: files in those folders that the program changes by itself. They are not put back. Name them in `expected` too |
| `expected` | What changes by itself, with the reason: `("setting:NAME", "why")` or `("file:/path", "why")`. `*` fits anything |
| `by_itself` | The same outside `folders`: `(("/path", ...), "why")`. `**` at the end is all of a folder |
| `program_folders` | The program itself. It is compared by size, time and rights |
| `image_files` | The files that say which image this is |
| `log_folders`, `log_names` | Where its logs are, and patterns for their names. The kernel and `/var/log/messages` are always read |
| `crash_logs` | Patterns with the folder in front, such as `"/tmp/*.crash"`. A new one is removed after a reversible test |
| `crash_folders` | Where a test of [screens](screens.md) looks for crash logs of enigma2 |
| `timers` | Shell: print `timer BEGIN END DISABLED` for every timer, in seconds since 1970; `DISABLED` is 0 or 1. With a timer that starts soon the receiver is busy |
| `stream_ports` | The ports at which it sends a channel to another device. With a connection there the receiver is busy |
| `recordings` | Shell: print the folders where recordings go. The files from before the test are below `$here/files` |
| `settings` | Settings of its own in `devices.yaml`, with their type: `{"port": int}` |
| `kinds` | Only for the kinds of places of dvb-testfarm that always run this system |
| `error` | The exception that a test gets when the program fails; `ProgramError` if you leave it out |

Shell is for the `sh` of the receiver, which can be an old busybox. Paths have no spaces.

A recording is seen without your help: it is a file with a name like `.ts` that the program has
open for writing.

## What a system does

| Method | Does |
|---|---|
| `properties()` | Returns what a test can ask for, as in `{"lantern.light": True}`. Start the names with that of the system |
| `versions(ask)` | Returns `version`, `commit`, `image` and `drivers`, as far as known. The [report](report.md) puts the name of the system before the version. `ask(script)` runs shell on the receiver and returns what it prints |
| `asleep(dut)` | Tells whether it is in standby; `None` when that is not known. Then standby is not put back |
| `sleep(dut)` | Puts it in standby, or raises `ProgramError`. It may return at once: dvb-testfarm asks `asleep` until it is |
| `wake(dut)` | The other way around |
| `protected(dut)` | Tells whether parental control is on; `None` when that is not known |
| `protect(dut, services, pin, menus)` | Turns parental control on with this pin, a text of at least four digits, for these services and menus and nothing else, or raises `ProgramError`. If the program must be off for that, call `dut.stop_program()` and `dut.start_program()` here. Raise `ValueError` for a pin or a name that cannot be, before anything changes |

Nothing turns parental control off: `folders` are put back after the test, also when it was cut
off. So `protect` may only change files there, or files that it gave to `dut.keep` first.

`dut` is the receiver of the test, so `dut.run` works. A web interface that listens on the
receiver is best asked from there too: that needs no open port and no password, as
[OpenWebif](openwebif.md) shows.

### Only when it has this

enigma2 can run Python inside itself, and take the files of one commit. Leave these out if your
system has nothing like it; `dut.python` then says that it cannot be done.

| Name | Meaning |
|---|---|
| `python_need` | The need with which a test asks for Python in the program |
| `python(ssh, source, timeout, wait)` | Runs it, and returns `{"result": ..., "pid": ...}` or `{"error": text, "pid": ...}`. Raises `ProgramGone` when the program ends |
| `file_needs` | Needs that put files on the receiver before the test, such as `enigma2.commit` |
| `offers(need, settings)` | Tells whether it can make this on request |
| `files_for(needs, place)` | Returns `{path: (bytes, mode)}` and what `versions` must say then. `None` for the bytes: there must be no such file. `raise place.wrong(what, why)` when the test asks for something that cannot be |
| `build_problem(files, ask=None)` | Returns why a build for `dut.install` cannot work, or an empty text. It is called before the files are copied, and with `ask` after that |
| `fill(script)` | Leave this one as it is. It puts the names in the scripts of dvb-testfarm |

## In a test

| Call | Does |
|---|---|
| `dut.system` | The system; `dut.system.name` is its name |
| `dut.stop_program()`, `dut.start_program()` | Stop and start the program. At every place with a system; for enigma2 the older names `stop_enigma2` and `start_enigma2` do the same |
| `dut.restart()` | Both |
| `dut.asleep()`, `dut.sleep()`, `dut.wake()` | [Standby](receiver.md#standby), on a receiver |
| `dut.protected()`, `dut.protect(services)` | [Parental control](receiver.md#parental-control), on a receiver |

[Screens](screens.md), [keys](compare.md) and `dvb_testfarm.settings` are about enigma2, and do not
work with another system.

## In a container

A [place of your own](your-place.md) that always runs the same system says so. Then the rule above
counts for it as well:

```python
class LanternPlace(Place):
    system = Lantern()
```

Without that line it has no system, and a test that names none can run there.

## Try it

Start with safe tests, on a receiver that nobody uses. Change something by hand during a test, and
see that the round notices it. Then a reversible test that writes one file, and look whether it is
as it was before, also after you stopped the test with Ctrl-C.
